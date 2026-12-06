"""CPU raster-to-vector pipeline for logos and flat illustrations."""
from dataclasses import dataclass
from io import BytesIO
import re
from time import perf_counter
import xml.etree.ElementTree as ET

import cairosvg
import numpy as np
from PIL import Image, ImageOps, ImageFilter
import vtracer

MAX_PIXELS = 24_000_000
TRACE_SIDE = 2304
SVG_NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', SVG_NS)
PATH_TAG = f'{{{SVG_NS}}}path'
SAFE_ATTRIBUTES = {'d', 'fill', 'fill-rule', 'transform', 'opacity', 'fill-opacity'}
FORMATS = {'svg': ('svg', 'image/svg+xml'), 'png2k': ('png', 'image/png'),
           'png4k': ('png', 'image/png'), 'png8k': ('png', 'image/png'),
           'pdf': ('pdf', 'application/pdf')}


@dataclass(frozen=True)
class Vector:
    svg: bytes
    width: int
    height: int
    paths: int
    segments: int
    error: float
    candidate: str
    seconds: float


def decode(data):
    with Image.open(BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as opened:
        if opened.width * opened.height > MAX_PIXELS:
            raise ValueError('Image exceeds 24 megapixels.')
        if getattr(opened, 'is_animated', False):
            raise ValueError('Upload a still image.')
        image = ImageOps.exif_transpose(opened).convert('RGBA')
        if not image.getbbox(alpha_only=True):
            raise ValueError('The image is fully transparent.')
        return image


def trace(image, original_size, **settings):
    buf = BytesIO()
    image.save(buf, 'PNG', compress_level=1)
    raw = vtracer.convert_bytes(buf.getvalue(), vtracer.Config(**settings))
    parsed = ET.fromstring(raw)
    width, height = original_size
    root = ET.Element(f'{{{SVG_NS}}}svg', {
        'width': str(width), 'height': str(height),
        'viewBox': f'0 0 {image.width} {image.height}',
        'preserveAspectRatio': 'none',
    })
    segments = 0
    count = 0
    for child in parsed.iter(PATH_TAG):
        attrs = {k: v for k, v in child.attrib.items() if k in SAFE_ATTRIBUTES}
        if not re.fullmatch(r'[MmZzLlHhVvCcSsQqTtAa0-9,.+eE\s-]+', attrs.get('d', '')):
            continue
        if not re.fullmatch(r'#[a-fA-F0-9]{3,8}', attrs.get('fill', '')):
            continue
        if 'transform' in attrs and not re.fullmatch(r'translate\([0-9., +eE-]+\)', attrs['transform']):
            continue
        ET.SubElement(root, PATH_TAG, attrs)
        count += 1
        segments += len(re.findall(r'[MmLlHhVvCcSsQqTtAa]', attrs['d']))
    if count == 0 or count > 12000 or segments > 150000:
        raise ValueError('This image exceeds the editable path limit.')
    return ET.tostring(root, encoding='utf-8'), count, segments


def restore_opacity(svg, source, path_count):
    """Estimate uniform fill opacity from interiors of cutout paths."""
    if path_count > 160:
        return svg
    sample = source.copy()
    sample.thumbnail((320, 320), Image.Resampling.LANCZOS)
    alpha = np.asarray(sample.getchannel('A'))
    partial = np.count_nonzero((alpha > 8) & (alpha < 247))
    if partial < max(6, np.count_nonzero(alpha) * .025):
        return svg
    root = ET.fromstring(svg)
    for child in root:
        region = ET.Element(root.tag, root.attrib)
        region.append(child)
        rendered = cairosvg.svg2png(bytestring=ET.tostring(region),
                                    output_width=sample.width, output_height=sample.height)
        with Image.open(BytesIO(rendered)) as mask:
            inside = np.asarray(mask.getchannel('A')) >= 245
        values = alpha[inside & (alpha > 8)]
        if values.size >= 4:
            opacity = float(np.median(values))
            if opacity < 250:
                child.set('fill-opacity', f'{opacity / 255:.4f}')
    return ET.tostring(root, encoding='utf-8')


def premultiplied(image):
    pixels = np.asarray(image.convert('RGBA'), dtype=np.float32) / 255
    pixels[..., :3] *= pixels[..., 3:]
    return pixels


def loss(reference, svg, size):
    png = cairosvg.svg2png(bytestring=svg, output_width=size[0], output_height=size[1])
    with Image.open(BytesIO(png)) as rendered:
        delta = np.abs(reference - premultiplied(rendered))
    # Normalize by visible signal so large margins have less influence.
    weight = np.maximum(reference[..., 3], .1)
    rgb_error = np.average(delta[..., :3].mean(axis=2), weights=weight)
    return float(.75 * rgb_error + .25 * delta[..., 3].mean())


def vectorize(data):
    start = perf_counter()
    source = decode(data)
    original_size = source.size
    # Keep a diagonal resample from distorting the original SVG viewport.
    source.thumbnail((TRACE_SIDE, TRACE_SIDE), Image.Resampling.LANCZOS)
    sample = source.copy()
    sample.thumbnail((900, 900), Image.Resampling.LANCZOS)
    reference = premultiplied(sample)
    alpha = source.getchannel('A')
    opaque = alpha.getextrema() == (255, 255)
    # Flat fills use palette-constrained tracing. Unfiltered and corner-sensitive
    # alternatives guard typography, thin strokes and legitimate small components.
    reduced = source
    if opaque:
        reduced = (source.convert('RGB').filter(ImageFilter.MedianFilter(3))
                   .quantize(colors=20, dither=Image.Dither.NONE).convert('RGBA'))
    common = {'mode': 'spline', 'path_precision': 3}
    if not opaque:
        common['hierarchical'] = 'cutout'
    candidates = [
        ('Detail', source, dict(filter_speckle=1, color_precision=7, layer_difference=16,
                                corner_threshold=57, length_threshold=3.5)),
        ('Flat color', reduced, dict(filter_speckle=4, color_precision=6, layer_difference=18,
                                     corner_threshold=63, length_threshold=4.4)),
        ('Sharp corners', source, dict(filter_speckle=2, color_precision=6, layer_difference=14,
                                       corner_threshold=44, length_threshold=3.5)),
    ]
    if not opaque:
        candidates.append(('Layered color', source, dict(hierarchical='stacked',
                          filter_speckle=2, color_precision=6, layer_difference=18,
                          corner_threshold=55, length_threshold=4.0)))
    best = None
    for label, image, settings in candidates:
        try:
            svg, count, segments = trace(image, original_size, **(common | settings))
        except ValueError:
            continue
        if not opaque:
            svg = restore_opacity(svg, source, count)
        error = loss(reference, svg, sample.size)
        rank = error + min(.014, count * .000015 + segments * .00000045)
        if best is None or rank < best[0]:
            best = rank, svg, count, segments, error, label
    if best is None:
        raise ValueError('No suitable vector reconstruction was found.')
    _, svg, count, segments, error, label = best
    return Vector(svg, *original_size, count, segments, error, label, perf_counter() - start)


def export(vector, kind):
    if kind == 'svg':
        return vector.svg
    if kind == 'pdf':
        return cairosvg.svg2pdf(bytestring=vector.svg)
    longest = {'png2k': 2048, 'png4k': 4096, 'png8k': 8192}[kind]
    scale = longest / max(vector.width, vector.height)
    return cairosvg.svg2png(bytestring=vector.svg,
                           output_width=max(1, round(vector.width * scale)),
                           output_height=max(1, round(vector.height * scale)))
