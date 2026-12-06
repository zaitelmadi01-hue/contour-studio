"""Vector quality benchmark for rasterized logo fixtures."""
import argparse
from io import BytesIO
from pathlib import Path

import cairosvg
import numpy as np
from PIL import Image

from studio.engine import decode, premultiplied, vectorize


def measure(path):
    data = path.read_bytes()
    vector = vectorize(data)
    source = decode(data)
    source.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    rendered = cairosvg.svg2png(bytestring=vector.svg,
                               output_width=source.width, output_height=source.height)
    with Image.open(BytesIO(rendered)) as candidate:
        base = premultiplied(source)
        trial = premultiplied(candidate)
        rmse = float(np.sqrt(np.mean((base - trial) ** 2)))
        alpha_iou = np.count_nonzero((base[..., 3] >= .5) & (trial[..., 3] >= .5))
        alpha_iou /= max(1, np.count_nonzero((base[..., 3] >= .5) | (trial[..., 3] >= .5)))
    print(f'{path.stem} | {vector.candidate} | {vector.paths} | {vector.segments} | '
          f'{rmse:.4f} | {alpha_iou:.4f} | {vector.seconds:.2f}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('files', nargs='+', type=Path)
    for path in parser.parse_args().files:
        measure(path)
