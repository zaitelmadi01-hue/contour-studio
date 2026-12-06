"""End-to-end browser smoke test. Requires Playwright and Chromium."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
import os
import tempfile
import xml.etree.ElementTree as ET

from PIL import Image
from playwright.sync_api import sync_playwright, expect

BASE = os.getenv('CONTOUR_TEST_URL', 'http://127.0.0.1:3001/studio/')
SAMPLE = Path(__file__).parents[1] / 'studio/static/sample.png'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        executable_path=os.getenv('CHROMIUM', '/usr/bin/chromium'),
        args=['--no-sandbox'],
    )
    page = browser.new_page(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
    failures = []
    page.on('pageerror', lambda error: failures.append(str(error)))
    page.goto(BASE)
    expect(page.get_by_role('heading', name='Turn logos into editable vectors.')).to_be_visible()
    with tempfile.TemporaryDirectory() as temporary:
        webp = Path(temporary) / 'raster.webp'
        jpg = Path(temporary) / 'raster.jpg'
        with Image.open(SAMPLE) as image:
            image.save(webp, lossless=True)
            image.convert('RGB').save(jpg, quality=88)
        page.locator('#files').set_input_files([SAMPLE, webp, jpg])
        expect(page.locator('#status')).to_contain_text('3 images ready', timeout=35000)
        expect(page.locator('#vector')).to_be_visible()
        assert page.locator('#vector').evaluate('(img) => img.decode().then(() => img.naturalWidth)') == 720
        page.get_by_role('button', name='Zoom in').click()
        assert page.locator('#original').evaluate('(img) => img.style.transform') == page.locator('#vector').evaluate('(img) => img.style.transform')
        page.locator('.surface').first.press('ArrowRight')
        assert '+ 20px' in page.locator('#vector').evaluate('(img) => img.style.transform')
        page.get_by_role('button', name='Reset pan and zoom').click()
        for kind, extension, expected_side in [('svg', 'svg', None), ('png2k', 'png', 2048),
                                                ('png4k', 'png', 4096), ('png8k', 'png', 8192),
                                                ('pdf', 'pdf', None)]:
            page.locator('#format').select_option(kind)
            with page.expect_download(timeout=45000) as event:
                page.get_by_role('button', name='Download selected').click()
            item = event.value
            assert item.suggested_filename == f'sample.{extension}'
            contents = item.path().read_bytes()
            if kind == 'svg':
                svg = ET.fromstring(contents)
                assert svg.findall('{http://www.w3.org/2000/svg}path')
                assert b'<image' not in contents
            elif kind == 'pdf':
                assert contents.startswith(b'%PDF-') and b'/Subtype /Image' not in contents
            else:
                with Image.open(BytesIO(contents)) as png:
                    assert png.format == 'PNG' and max(png.size) == expected_side
                    assert png.getpixel((0, 0))[3] == 0
        page.locator('#format').select_option('svg')
        with page.expect_download() as event:
            page.get_by_role('button', name='Download all ZIP').click()
        with ZipFile(event.value.path()) as archive:
            assert sorted(archive.namelist()) == ['raster (2).svg', 'raster.svg', 'sample.svg']
            assert archive.testzip() is None
    if screenshot := os.getenv('CONTOUR_TEST_SCREENSHOT'):
        page.screenshot(path=screenshot, full_page=True)
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.locator('body').evaluate('(body) => body.scrollWidth') <= 390
    expect(page.get_by_role('button', name='Choose images')).to_be_visible()
    assert not failures, failures
    browser.close()
print('Browser smoke: PNG/JPEG/WebP upload, SVG preview, linked zoom/pan, five exports, batch ZIP, responsive layout.')
