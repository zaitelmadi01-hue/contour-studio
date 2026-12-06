from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Literal
from urllib.parse import quote
from zipfile import ZipFile, ZIP_DEFLATED
import os
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import UnidentifiedImageError, Image
from starlette.concurrency import run_in_threadpool

from .engine import FORMATS, Vector, export, vectorize

MAX_BYTES = 12 * 1024 * 1024
MAX_BATCH = 12
TTL = 3600
CACHE_CAPACITY = 96
CACHE_BYTES = 24 * 1024 * 1024
STATIC = Path(__file__).parent / 'static'
Format = Literal['svg', 'png2k', 'png4k', 'png8k', 'pdf']


@dataclass(frozen=True)
class Conversion:
    name: str
    vector: Vector
    created: float


class ConversionStore:
    """Ephemeral result storage, replaceable with a shared tenant-scoped store."""
    def __init__(self):
        self.items = OrderedDict()
        self.lock = Lock()
        self.size = 0

    def put(self, name, vector):
        token = token_urlsafe(24)
        with self.lock:
            now = monotonic()
            self.items[token] = Conversion(name, vector, now)
            self.size += len(vector.svg)
            while self.items and (len(self.items) > CACHE_CAPACITY or self.size > CACHE_BYTES
                                  or now - next(iter(self.items.values())).created >= TTL):
                _, expired = self.items.popitem(last=False)
                self.size -= len(expired.vector.svg)
        return token

    def get(self, token):
        with self.lock:
            item = self.items.get(token)
            if item and monotonic() - item.created < TTL:
                return item
            if item:
                del self.items[token]
                self.size -= len(item.vector.svg)
        raise HTTPException(404, 'This conversion expired. Upload the image again.')


class Batch(BaseModel):
    tokens: list[str] = Field(min_length=1, max_length=MAX_BATCH)
    format: Format = 'svg'


app = FastAPI(title='Contour Studio', docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/studio/assets', StaticFiles(directory=STATIC), name='assets')
store = ConversionStore()
cpu_slot = BoundedSemaphore(max(1, int(os.environ.get('CONTOUR_WORKERS', '1'))))


@app.middleware('http')
async def response_headers(request, call_next):
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers.setdefault('Content-Security-Policy', (
        "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"
    ))
    if request.url.path.startswith('/studio/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.get('/')
def home():
    return RedirectResponse('/studio/')


@app.get('/studio/')
def studio():
    return FileResponse(STATIC / 'index.html')


@app.get('/health')
def health():
    return {'status': 'ok'}


def run_limited(operation, *args):
    if not cpu_slot.acquire(blocking=False):
        raise HTTPException(429, 'The converter is busy. Try again in a moment.',
                            headers={'Retry-After': '2'})
    try:
        return operation(*args)
    finally:
        cpu_slot.release()


@app.post('/studio/api/convert', status_code=201)
async def convert(request: Request, filename: str = 'image.png'):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, 'Upload a file smaller than 12 MB.')
        data.extend(chunk)
    clean_name = re.sub(r'[\x00-\x1f\x7f]', '', filename.replace('\\', '/').rsplit('/', 1)[-1])
    stem = Path(clean_name).stem.strip(' .')[:160] or 'image'
    try:
        vector = await run_in_threadpool(run_limited, vectorize, bytes(data))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as error:
        message = str(error) if type(error) is ValueError else 'Upload a valid PNG, JPEG, or WebP image.'
        raise HTTPException(422, message) from error
    token = store.put(stem, vector)
    return {'token': token, 'filename': stem, 'width': vector.width, 'height': vector.height,
            'paths': vector.paths, 'segments': vector.segments,
            'error': round(vector.error, 5), 'seconds': round(vector.seconds, 2),
            'preview': f'api/result/{token}/preview'}


def attachment(name):
    fallback = re.sub('[^a-zA-Z0-9_.-]', '_', name)
    return {'Content-Disposition': f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"}


@app.get('/studio/api/result/{token}/preview')
def preview(token: str):
    return Response(store.get(token).vector.svg, media_type='image/svg+xml',
                    headers={'Content-Security-Policy': "default-src 'none'; sandbox"})


@app.get('/studio/api/result/{token}/download/{kind}')
def download(token: str, kind: Format):
    item = store.get(token)
    extension, mime = FORMATS[kind]
    return Response(run_limited(export, item.vector, kind), media_type=mime,
                    headers=attachment(f'{item.name}.{extension}'))


def build_zip(items, kind):
    output = BytesIO()
    extension, _ = FORMATS[kind]
    names = set()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED, compresslevel=3) as archive:
        for item in items:
            name = item.name
            suffix = 2
            while f'{name}.{extension}'.casefold() in names:
                name = f'{item.name} ({suffix})'
                suffix += 1
            member = f'{name}.{extension}'
            names.add(member.casefold())
            archive.writestr(member, export(item.vector, kind))
            if output.tell() > 64 * 1024 * 1024:
                raise HTTPException(413, 'This batch ZIP exceeds 64 MB. Try fewer images.')
    return output.getvalue()


@app.post('/studio/api/batch')
def batch(body: Batch):
    items = [store.get(token) for token in body.tokens]
    return Response(run_limited(build_zip, items, body.format),
                    media_type='application/zip', headers=attachment('Contour-Studio.zip'))
