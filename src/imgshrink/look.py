"""How different do two versions of a picture look?

A structural-similarity score on brightness. It is what lets every image get
its own quality setting: a foggy sky survives far stronger compression than a
page of small text.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

WINDOW = 8
BLOCK = 4  # windows are averaged in blocks, so one bad area can't hide
TILE = 384


def sample(im: Image.Image) -> Image.Image:
    """A mosaic of full-resolution tiles that stands in for a large picture."""
    if im.width * im.height <= 1_300_000:
        return im
    nx, ny = (min(3, max(1, n // TILE)) for n in im.size)
    w, h = min(TILE, im.width), min(TILE, im.height)
    out = Image.new(im.mode, (nx * w, ny * h))
    if im.mode == "P":
        out.putpalette(im.getpalette())
    for i in range(nx):
        for j in range(ny):
            x = (im.width - w) * (2 * i + 1) // (2 * nx) // 16 * 16
            y = (im.height - h) * (2 * j + 1) // (2 * ny) // 16 * 16
            out.paste(im.crop((x, y, x + w, y + h)), (i * w, j * h))
    return out


def _gray(im: Image.Image) -> np.ndarray:
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, (128, 128, 128, 255)), im)
    return np.asarray(im.convert("L"), dtype=np.float32)


def _windows(a: np.ndarray) -> np.ndarray:
    """Means of 8x8 windows placed every 4 pixels."""
    half = WINDOW // 2
    h, w = a.shape[0] // half * half, a.shape[1] // half * half
    cells = a[:h, :w].reshape(h // half, half, w // half, half).mean(axis=(1, 3))
    return (cells[:-1, :-1] + cells[1:, :-1] + cells[:-1, 1:] + cells[1:, 1:]) / 4


def similarity(a: Image.Image, b: Image.Image, soften: bool = False) -> float:
    """1.0 means identical; about 0.95 is where close inspection shows changes.

    `soften` blurs both slightly, the way an eye blends dithered dots, while
    banding and lost detail still count.
    """
    if soften:
        a, b = (x.convert("RGBA").convert("RGBa").filter(ImageFilter.GaussianBlur(1.3))
                 .convert("RGBA") for x in (a, b))
    x, y = _gray(a), _gray(b)
    if min(x.shape) < WINDOW * 2:
        return 1.0 - float(np.abs(x - y).mean()) / 64
    mx, my = _windows(x), _windows(y)
    vx = _windows(x * x) - mx * mx
    vy = _windows(y * y) - my * my
    cov = _windows(x * y) - mx * my
    c1, c2 = 6.5025, 58.5225
    s = ((2 * mx * my + c1) * (2 * cov + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2))
    n = WINDOW // 2 * BLOCK // 2
    h, w = s.shape[0] // n * n, s.shape[1] // n * n
    if not h or not w:
        return float(s.mean())
    blocks = s[:h, :w].reshape(h // n, n, w // n, n).mean(axis=(1, 3))
    return float((blocks.mean() + np.percentile(blocks, 5)) / 2)


def has_fine_colour(im: Image.Image) -> bool:
    """True when halving colour resolution would smear edges, as in red text."""
    if im.mode != "RGB":
        return False
    for band in im.convert("YCbCr").split()[1:]:
        small = band.reduce(2).resize(band.size, Image.Resampling.BILINEAR)
        d = np.abs(np.asarray(band, np.int16) - np.asarray(small, np.int16))
        if np.percentile(d, 99.5) > 26:
            return True
    return False
