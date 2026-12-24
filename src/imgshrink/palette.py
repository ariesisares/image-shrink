"""Reduce a picture to 256 well-chosen colours, which makes PNGs far smaller."""

from __future__ import annotations

import numpy as np
from PIL import Image


def _histogram(px: np.ndarray, limit: int = 60_000):
    """Distinct colours, merged until there are few enough: means, counts, labels."""
    for bits in (6, 5, 4):
        key = np.zeros(len(px), np.uint32)
        for c in range(px.shape[1]):
            key = (key << bits) | (px[:, c] >> (8 - bits))
        _, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)
        if len(counts) <= limit:
            break
    means = np.stack(
        [np.bincount(inverse, px[:, c], len(counts)) for c in range(px.shape[1])], 1
    ) / counts[:, None]
    return means.astype(np.float32), counts.astype(np.float32), inverse


def _nearest(colors: np.ndarray, centers: np.ndarray) -> np.ndarray:
    out = np.empty(len(colors), np.int64)
    norm = (centers * centers).sum(1)
    for i in range(0, len(colors), 8192):
        part = colors[i : i + 8192]
        out[i : i + 8192] = (norm - 2 * part @ centers.T).argmin(1)
    return out


def _seen(c: np.ndarray) -> np.ndarray:
    """Colours as they appear: nearly transparent ones matter little."""
    if c.shape[1] == 3:
        return c
    a = c[:, 3:4]
    return np.concatenate([c[:, :3] * a / 255, a * 1.5], 1)


def _choose(px: np.ndarray, count: int, rounds: int = 6):
    """Pick `count` representative colours with weighted k-means."""
    means, counts, inverse = _histogram(px)
    points, weight = _seen(means), np.sqrt(counts)  # sqrt keeps small accents alive
    count = min(count, len(means))
    # Start from evenly spread samples along a rough colour ordering.
    order = np.lexsort(means.T[::-1] // 32)
    centers = means[order[np.linspace(0, len(order) - 1, count).astype(int)]].copy()
    label = np.zeros(len(points), np.int64)
    for _ in range(rounds):
        label = _nearest(points, _seen(centers))
        total = np.bincount(label, weight, count)
        used = total > 0
        for c in range(means.shape[1]):
            centers[used, c] = np.bincount(label, weight * means[:, c], count)[used] / total[used]
        if (~used).any():
            # Give unused slots to the colours that are currently worst served.
            err = ((points - _seen(centers)[label]) ** 2).sum(1) * weight
            worst = np.argsort(err)[::-1][: int((~used).sum())]
            centers[np.flatnonzero(~used)[: len(worst)]] = means[worst]
    table = np.clip(np.round(centers), 0, 255).astype(np.uint8)
    return table, _nearest(points, _seen(table.astype(np.float32)))[inverse]


def _dithered(im: Image.Image, table: np.ndarray) -> np.ndarray:
    """Map an RGB image to a palette, spreading the error so gradients stay smooth."""
    pal = Image.new("P", (1, 1))
    flat = table.tobytes()
    pal.putpalette(flat + flat[:3] * (256 - len(table)))
    index = np.asarray(im.quantize(palette=pal, dither=Image.Dither.FLOYDSTEINBERG)).reshape(-1)
    index = np.where(index < len(table), index, 0).astype(np.uint8)

    # Pillow's colour lookup is approximate and now and then picks something far
    # off, which shows as stray dots. Send those pixels to their true nearest.
    px = np.asarray(im).reshape(-1, 3).astype(np.int16)
    off = np.abs(table[index].astype(np.int16) - px).max(1)
    suspects = np.flatnonzero(off > 24)
    if len(suspects):
        colours, back = np.unique(px[suspects], axis=0, return_inverse=True)
        best = _nearest(colours.astype(np.float32), table.astype(np.float32))[back.reshape(-1)]
        least = np.abs(table[best].astype(np.int16) - px[suspects]).max(1)
        wrong = off[suspects] > least + 20
        index[suspects[wrong]] = best[wrong]
    return index.reshape(im.height, im.width)


def _median_cut(im: Image.Image, count: int) -> np.ndarray:
    # About a hundred thousand evenly spaced pixels represent any picture well.
    step = max(1, int(np.ceil((im.width * im.height / 160_000) ** 0.5)))
    if step > 1:
        im = Image.fromarray(np.ascontiguousarray(np.asarray(im)[::step, ::step]))
    small = im.quantize(count, Image.Quantize.MEDIANCUT, kmeans=1)
    used = np.flatnonzero(np.bincount(np.asarray(small).reshape(-1), minlength=256))
    return np.array(small.getpalette(), np.uint8).reshape(-1, 3)[used]


def reduce_colours(im: Image.Image) -> Image.Image:
    """Return a 256-colour version of an RGB or RGBA picture."""
    if im.mode != "RGBA":
        table = _median_cut(im, 256)
        out = Image.fromarray(_dithered(im, table), "L")
        out = Image.frombytes("P", im.size, out.tobytes())
        out.putpalette(table.tobytes())
        return out

    # Soft edges get their own see-through colours; the solid part is dithered.
    px = np.asarray(im).reshape(-1, 4)
    alpha = px[:, 3]
    solid, soft = alpha == 255, (alpha > 0) & (alpha < 255)
    index = np.zeros(len(px), np.uint8)  # entry 0 is fully transparent
    table = [np.zeros((1, 4), np.uint8)]
    n_soft = 0
    if soft.any():
        share = soft.sum() / max(1, (alpha > 0).sum())
        room = 255 if not solid.any() else int(np.clip(255 * share ** 0.5, 24, 200))
        colours, label = _choose(px[soft], room)
        n_soft = len(colours)
        index[soft] = label + 1
        table.append(colours)
    if solid.any():
        # Hidden pixels take a neutral solid colour so they don't steal entries.
        body = px[:, :3].copy()
        body[~solid] = np.median(px[solid][:: max(1, int(solid.sum()) // 50_000), :3], axis=0)
        rgb = Image.frombytes("RGB", im.size, body.tobytes())
        colours = _median_cut(rgb, 255 - n_soft)
        index[solid] = _dithered(rgb, colours).reshape(-1)[solid] + 1 + n_soft
        table.append(np.concatenate([colours, np.full((len(colours), 1), 255, np.uint8)], 1))
    full = np.concatenate(table)
    out = Image.frombytes("P", im.size, index.tobytes())
    out.putpalette(full[:, :3].tobytes())
    out.info["transparency"] = full[: 1 + n_soft, 3].tobytes()
    return out
