"""Synthetic pictures that behave like the real thing."""

import functools
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter


@functools.lru_cache
def photo(w=1800, h=1200):
    base = Image.merge("RGB", [
        Image.linear_gradient("L").resize((w, h)), Image.radial_gradient("L").resize((w, h)),
        Image.linear_gradient("L").rotate(90).resize((w, h))])
    d = ImageDraw.Draw(base)
    rnd = random.Random(3)
    for i in range(60):
        x, y, r = rnd.randrange(w), rnd.randrange(h), rnd.randrange(20, w // 9)
        d.ellipse([x, y, x + r, y + r], fill=tuple(rnd.randrange(256) for _ in range(3)))
    d.rectangle([0, 0, w // 4, h // 6], fill=(230, 20, 20))  # makes orientation visible
    noise = Image.effect_noise((w, h), 18).filter(ImageFilter.GaussianBlur(0.7))
    return ImageChops.overlay(base, Image.merge("RGB", [noise] * 3))


def graphic(w=1200, h=800):
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    rnd = random.Random(1)
    for _ in range(300):
        x, y = rnd.randrange(w), rnd.randrange(h)
        d.rectangle([x, y, x + rnd.randrange(90), y + 12],
                    fill=rnd.choice([(200, 30, 30), (20, 60, 160), (40, 40, 40)]))
    return im


def logo(w=900, h=700):
    """Soft edges and a gradient on transparency."""
    im = photo(w, h).filter(ImageFilter.GaussianBlur(12)).convert("RGBA")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse([80, 60, w - 80, h - 60], fill=255)
    im.putalpha(mask.filter(ImageFilter.GaussianBlur(3)))
    return im
