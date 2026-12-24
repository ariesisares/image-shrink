"""Compress one image: decode, resize, find the right quality, encode, verify."""

from __future__ import annotations

import io
import os
import shutil
import threading
import warnings
from dataclasses import dataclass
from pathlib import Path

import mozjpeg_lossless_optimization as mozjpeg
import oxipng
import pi_heif
from PIL import Image, ImageChops, ImageCms, ImageOps, UnidentifiedImageError

from . import look
from .palette import reduce_colours

pi_heif.register_heif_opener()
Image.MAX_IMAGE_PIXELS = 300_000_000
warnings.simplefilter("ignore", Image.DecompressionBombWarning)

EXTENSIONS = {".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp", ".avif", ".heic", ".heif",
              ".gif", ".bmp", ".tif", ".tiff", ".jp2"}
PHOTO_PNG = "Photo saved as PNG. JPEG or WebP is much smaller"
SUFFIX = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "AVIF": ".avif"}


@dataclass(frozen=True)
class Level:
    """How alike the result must look, and the quality range to search."""

    score: float
    jpeg: tuple[int, int]
    webp: tuple[int, int]
    avif: tuple[int, int]
    rank: int


LEVELS = {
    "light": Level(0.975, (72, 92), (72, 92), (58, 82), 1),
    "balanced": Level(0.94, (60, 84), (58, 84), (48, 72), 2),
    "strong": Level(0.89, (42, 74), (40, 74), (36, 62), 3),
}

TAG_ORIENTATION, TAG_EXIF, TAG_GPS, TAG_MAKERNOTE = 274, 34665, 34853, 37500
TAG_PROCESSED = 11  # "ProcessingSoftware": how we recognise our own output
MARK = "Image Shrink "
# Descriptive tags worth keeping; everything else describes the old encoding.
KEEP_TAGS = {270, 271, 272, 282, 283, 296, 305, 306, 315, 18246, 33432,
             40091, 40092, 40093, 40094, 40095}


class ImageError(Exception):
    """A problem worth showing to the user as-is."""


@dataclass(frozen=True)
class Settings:
    level: str = "balanced"
    target_bytes: int | None = None  # overrides the level when set
    format: str = "keep"  # "keep", "JPEG", "WEBP" or "AVIF"
    max_edge: int | None = None
    keep_details: bool = True  # date, camera, location


@dataclass
class Result:
    original_size: int
    new_size: int
    output: str
    copied: bool = False  # nothing to gain: the output is the original file
    note: str = ""


# ------------------------------------------------------------- reading


@dataclass
class _Source:
    im: Image.Image
    format: str
    size: tuple[int, int]
    data: bytes
    icc: bytes | None
    exif: Image.Exif
    xmp: bytes | None
    dpi: tuple | None
    jpeg_quality: int | None
    mark: int  # level rank this app already applied, 0 if none
    private: bool  # carries details such as date, camera or location
    frames: Image.Image | None = None


def _jpeg_quality(im) -> int | None:
    """Estimate the quality setting a JPEG was saved with, from its tables."""
    tables = getattr(im, "quantization", None)
    if not tables or 0 not in tables:
        return None
    base = 3688  # sum of the standard luminance table, which is quality 50
    scale = sum(tables[0]) * 100 / base
    q = (200 - scale) / 2 if scale <= 100 else 5000 / scale
    return max(1, min(100, round(q)))


def _usable_icc(icc: bytes | None, mode: str) -> bytes | None:
    if not icc or len(icc) < 128:
        return None
    space = {"L": b"GRAY", "RGB": b"RGB ", "RGBA": b"RGB ", "CMYK": b"CMYK"}.get(mode)
    if icc[16:20] != space:
        return None
    if space == b"RGB ":
        try:
            name = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc)))
            if "srgb" in name.lower():
                return None  # what every viewer assumes anyway
        except (ImageCms.PyCMSError, OSError):
            return None
    return icc


def _to_srgb(im: Image.Image, icc: bytes | None) -> Image.Image:
    if icc and icc[16:20] == b"CMYK":
        try:
            return ImageCms.profileToProfile(
                im, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                ImageCms.createProfile("sRGB"), outputMode="RGB")
        except (ImageCms.PyCMSError, OSError):
            pass
    return im.convert("RGB")


def _read(path: Path, s: Settings) -> _Source:
    try:
        data = path.read_bytes()
        im = Image.open(io.BytesIO(data))
        fmt = {"MPO": "JPEG"}.get(im.format, im.format)
        frames = getattr(im, "n_frames", 1)
        if fmt == "TIFF" and frames > 1:
            raise ImageError("Multi-page TIFF files aren't supported")
        animated = frames > 1 and fmt in ("GIF", "WEBP", "PNG", "AVIF")
        size = im.size
        exif = im.getexif()
        info = dict(im.info)
        quality = _jpeg_quality(im) if fmt == "JPEG" else None
        turned = exif.get(TAG_ORIENTATION, 1)
        if fmt == "JPEG" and s.max_edge and max(size) > s.max_edge * 2:
            im.draft(None, tuple(max(1, d * s.max_edge * 2 // max(size)) for d in size))
        im.load()
        text = im.text if fmt == "PNG" else None
    except ImageError:
        raise
    except UnidentifiedImageError as e:
        raise ImageError("Not an image this app can read") from e
    except Image.DecompressionBombError as e:
        raise ImageError("This image is too large to process") from e
    except FileNotFoundError as e:
        raise ImageError("The file was moved or deleted") from e
    except (OSError, SyntaxError, ValueError, EOFError) as e:
        if isinstance(e, PermissionError):
            raise ImageError("Can't open the file") from e
        raise ImageError("This image is damaged") from e

    mark = 0
    label = exif.get(TAG_PROCESSED, "")
    if isinstance(label, str) and label.startswith(MARK):
        mark = next((v.rank for k, v in LEVELS.items() if label == MARK + k), 0)

    seq = None
    if animated:
        seq = im
    else:
        if im.mode.startswith("I") or im.mode == "F":
            raise ImageError("Scientific 16-bit greyscale images aren't supported")
        if im.mode in ("P", "PA", "LA", "La", "RGBa"):
            clear = im.mode != "P" or "transparency" in im.info
            im = im.convert("RGBA" if clear else "RGB")
        elif im.mode in ("1",):
            im = im.convert("L")
        elif im.mode not in ("L", "RGB", "RGBA", "CMYK"):
            im = im.convert("RGB")
        if im.mode == "RGB" and "transparency" in im.info:
            im = im.convert("RGBA")
        if im.mode == "RGBA" and im.getchannel("A").getextrema()[0] == 255:
            im = im.convert("RGB")
        if fmt != "HEIF" and turned != 1:  # the HEIF reader already rotates
            im = ImageOps.exif_transpose(im)
            if turned in (5, 6, 7, 8):
                size = size[::-1]
        im.info = {}  # or Pillow would quietly copy old comments and details along
    harmless = {TAG_ORIENTATION, TAG_PROCESSED, 256, 257, 282, 283, 296, 531}
    private = bool(set(exif) - harmless or text or any(
        info.get(k) for k in ("xmp", "XML:com.adobe.xmp", "photoshop", "comment")))
    xmp = info.get("xmp")
    if isinstance(xmp, str):
        xmp = xmp.encode()
    if xmp and (b"hdrgm" in xmp or b"Container" in xmp or len(xmp) > 60_000):
        xmp = None  # refers to HDR extras that don't survive re-encoding
    return _Source(im, fmt, size, data, info.get("icc_profile"), exif, xmp,
                   info.get("dpi"), quality, mark, private, seq)


def _details(src: _Source, level: str, keep: bool) -> bytes:
    out = Image.Exif()
    if keep:
        for tag in KEEP_TAGS & set(src.exif):
            out[tag] = src.exif[tag]
        for sub in (TAG_EXIF, TAG_GPS):
            values = dict(src.exif.get_ifd(sub))
            for drop in (TAG_MAKERNOTE, 40962, 40963, 40965):
                values.pop(drop, None)
            if values:
                out.get_ifd(sub).update(values)
    out[TAG_PROCESSED] = MARK + level
    try:
        return out.tobytes()
    except Exception:  # malformed camera data: keep the picture, drop the details
        clean = Image.Exif()
        clean[TAG_PROCESSED] = MARK + level
        return clean.tobytes()


# ------------------------------------------------------------ encoding


def _save(im: Image.Image, fmt: str, q: int, final: bool, **meta) -> bytes:
    buf = io.BytesIO()
    if fmt == "JPEG":
        sub = meta.pop("subsampling", "4:2:0")
        if im.mode == "CMYK":
            sub = "4:4:4"
        im.save(buf, "JPEG", quality=q, subsampling=sub, optimize=final, progressive=final, **meta)
        if final:
            try:
                return mozjpeg.optimize(buf.getvalue(), copy=mozjpeg.COPY_MARKERS.ALL)
            except ValueError:
                pass
    elif fmt == "WEBP":
        meta.pop("subsampling", None)
        im.save(buf, "WEBP", quality=q, method=5 if final else 3, **meta)
    else:
        sub = meta.pop("subsampling", "4:2:0")
        im.save(buf, "AVIF", quality=q, speed=6 if final else 8, subsampling=sub, max_threads=2, **meta)
    return buf.getvalue()


def _decode(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def _find_quality(im, fmt: str, level: Level, sub: str) -> int:
    """Lowest quality whose result still looks alike enough."""
    lo, hi = getattr(level, fmt.lower())
    part = look.sample(im)

    def good(q):
        return look.similarity(part, _decode(_save(part, fmt, q, False, subsampling=sub))) >= level.score

    if good(lo):
        return lo
    while hi - lo > 3:
        mid = (lo + hi) // 2
        if good(mid):
            hi = mid
        else:
            lo = mid
    return hi


def _png(im: Image.Image, score: float, **meta) -> bytes:
    """Smallest PNG that passes: 256 colours if that looks right, else lossless."""

    def pack(x, level):
        buf = io.BytesIO()
        x.save(buf, "PNG", compress_level=1, **meta)
        return oxipng.optimize_from_memory(buf.getvalue(), level=level, strip=oxipng.StripChunks.none())

    if im.mode == "CMYK":
        raise ValueError("PNG has no CMYK")
    few = im.getcolors(256)
    if few or im.mode == "L":
        return pack(im, 3)
    small = reduce_colours(im)
    if look.similarity(look.sample(im), look.sample(small), soften=True) >= score:
        return pack(small, 3)
    return pack(im, 2)


def _fit(im: Image.Image, max_edge: int | None) -> Image.Image:
    if not max_edge or max(im.size) <= max_edge:
        return im
    k = max_edge / max(im.size)
    size = tuple(max(1, round(d * k)) for d in im.size)
    return im.resize(size, Image.Resampling.LANCZOS)


def _is_graphic(im: Image.Image) -> bool:
    return im.getcolors(256) is not None


def _output_format(src: _Source, wanted: str) -> tuple[str, str]:
    clear = src.im.mode == "RGBA"
    if wanted == "JPEG" and clear:
        return "PNG", "Has transparency, so it was saved as PNG"
    if wanted != "keep":
        return wanted, ""
    if src.format in SUFFIX:
        return src.format, ""
    if src.format == "GIF" or clear or (src.format != "HEIF" and _is_graphic(src.im)):
        return "PNG", ""
    return "JPEG", ""


def _encode(src: _Source, s: Settings) -> tuple[bytes, str, str]:
    fmt, note = _output_format(src, s.format)
    im = src.im
    if im.mode == "CMYK" and fmt != "JPEG":
        im, src.icc = _to_srgb(im, src.icc), None
    im = _fit(im, s.max_edge)
    meta: dict = {}
    if icc := _usable_icc(src.icc, im.mode):
        meta["icc_profile"] = icc
    if s.keep_details and src.xmp and fmt != "PNG":
        meta["xmp"] = src.xmp
    if s.keep_details and src.dpi and fmt in ("JPEG", "PNG"):
        meta["dpi"] = tuple(float(d) for d in src.dpi)

    if s.target_bytes:
        meta["exif"] = _details(src, "strong", s.keep_details)
        data, fits = _encode_to_size(im, fmt, s.target_bytes, meta)
        if not fits:
            note = "This is the smallest it can go"
        return data, fmt, note

    level = LEVELS[s.level]
    meta["exif"] = _details(src, s.level, s.keep_details)
    if fmt == "PNG":
        data = _png(im, level.score, **meta)
        if im.mode == "RGB" and len(data) > 100_000 and im.getcolors(60_000) is None:
            note = PHOTO_PNG
        return data, fmt, note
    sub = "4:4:4" if s.level == "light" or look.has_fine_colour(look.sample(im)) else "4:2:0"
    q = _find_quality(im, fmt, level, sub)
    if fmt == "JPEG" and src.format == "JPEG" and src.jpeg_quality:
        q = min(q, src.jpeg_quality)
    data = _save(im, fmt, q, True, subsampling=sub, **meta)
    if fmt == "WEBP" and _is_graphic(im):
        buf = io.BytesIO()
        im.save(buf, "WEBP", lossless=True, quality=80, method=5, **meta)
        if buf.tell() <= len(data) * 1.1:
            data = buf.getvalue()  # exact pixels for about the same size
    return data, fmt, note


def _encode_to_size(im, fmt: str, target: int, meta: dict) -> tuple[bytes, bool]:
    """Lower quality first; shrink the picture only when that isn't enough."""
    best = None
    for _ in range(14):
        if fmt == "PNG":
            data = _png(im, 0.0 if best else 0.94, **meta)
            if len(data) > target and not best:
                data = min(data, _png(im, 0.0, **meta), key=len)
        else:
            lo, hi = 38, 90
            data = _save(im, fmt, lo, True, **meta)
            while len(data) <= target and hi - lo > 2:
                mid = (lo + hi + 1) // 2
                trial = _save(im, fmt, mid, True, **meta)
                if len(trial) <= target:
                    lo, data = mid, trial
                else:
                    hi = mid
        if best is None or len(data) < len(best):
            best = data
        if len(best) <= target:
            return best, True
        if max(im.size) < 96:
            break
        k = max(0.5, min(0.9, (target / len(data)) ** 0.5))
        im = im.resize(tuple(max(1, round(d * k)) for d in im.size), Image.Resampling.LANCZOS)
    return best, False


def _encode_animation(src: _Source, s: Settings) -> bytes:
    im, frames, times = src.frames, [], []
    for i in range(im.n_frames):
        im.seek(i)
        frame = _fit(im.convert("RGBA"), s.max_edge)
        frame.info = {}
        frames.append(frame)
        times.append(im.info.get("duration", 100) or 100)
    buf = io.BytesIO()
    q = {"light": 80, "balanced": 65, "strong": 45}[s.level]
    frames[0].save(buf, "WEBP", save_all=True, append_images=frames[1:], duration=times,
                   loop=im.info.get("loop", 1), quality=q, method=4, minimize_size=True,
                   exif=_details(src, s.level, s.keep_details))
    return buf.getvalue()


def _check(data: bytes, src: Image.Image) -> None:
    """Decode what is about to be written and make sure it is the same picture."""
    im = _decode(data)
    a, b = (x.convert("RGBA").resize((48, 48), Image.Resampling.BOX) for x in (src, im))
    clear = Image.new("RGBA", a.size, (128, 128, 128, 255))
    d = ImageChops.difference(
        *(Image.alpha_composite(clear, x).convert("L") for x in (a, b)))
    if abs(im.width / im.height - src.width / src.height) > 0.05 * src.width / src.height \
            and min(im.size) > 20 or d.getextrema()[1] > 60:
        raise ImageError("The compressed copy didn't match the original, so it was discarded")


# ------------------------------------------------------------- writing

_claim = threading.Lock()


def claim_path(folder: Path, stem: str, suffix: str, replace: Path | None) -> Path:
    """Reserve an output name without ever overwriting someone else's file."""
    with _claim:
        folder.mkdir(parents=True, exist_ok=True)
        if replace and replace.parent == folder and replace.suffix == suffix and replace.exists():
            return replace
        n = 1
        while True:
            path = folder / (f"{stem}{suffix}" if n == 1 else f"{stem}-{n}{suffix}")
            try:
                path.open("xb").close()
                return path
            except FileExistsError:
                n += 1


def _write(path: Path, source: Path, data: bytes | None, tag: str) -> None:
    tmp = path.with_name(f".imgshrink-{tag}-{threading.get_ident()}.tmp")
    try:
        if data is None:
            shutil.copyfile(source, tmp)
        else:
            tmp.write_bytes(data)
        info = source.stat()
        os.utime(tmp, (info.st_atime, info.st_mtime))  # keep date order in folders
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        if path.exists() and path.stat().st_size == 0:
            path.unlink()
        raise


def compress(source: str | Path, folder: str | Path, settings: Settings | None = None,
             replace: str | Path | None = None) -> Result:
    """Compress `source` into `folder`. The original is never modified.

    `replace` is an earlier output of ours that this run supersedes.
    """
    source, folder, s = Path(source), Path(folder), settings or Settings()
    src = _read(source, s)
    original = len(src.data)
    resized = bool(s.max_edge and max(src.size) > s.max_edge)
    convert = s.format != "keep" and s.format != src.format
    strip = src.private and not s.keep_details
    data, fmt, note = None, src.format, ""

    rank = 3 if s.target_bytes else LEVELS[s.level].rank
    if src.frames is not None:
        if s.format == "WEBP" or (s.format == "keep" and src.format == "WEBP" and not src.mark):
            data, fmt, convert = _encode_animation(src, s), "WEBP", s.format != "keep"
        else:
            note, convert = "Animations are only compressed when saving as WebP", False
            if strip and src.format != "GIF":
                raise ImageError("Can't remove photo details from this animation. Save as WebP instead")
    elif s.target_bytes and original <= s.target_bytes and not (resized or convert or strip):
        note = "Already under the size limit"
    elif src.mark >= rank and not (resized or convert or strip or s.target_bytes):
        note = "Already compressed by this app"
    else:
        try:
            data, fmt, note = _encode(src, s)
            _check(data, src.im)
        except ImageError:
            raise
        except (OSError, ValueError) as e:
            raise ImageError(f"Couldn't save this image as {fmt}: {e}") from e
        except MemoryError as e:
            raise ImageError("Not enough memory for this image") from e

    # A copy must never leak details the user asked to remove, nor ignore a new
    # format, size or limit. Otherwise a second lossy pass has to be worth it.
    over = s.target_bytes and original > s.target_bytes and data and len(data) < original
    asked = convert or resized or strip or over
    if data is not None and not asked and len(data) >= original * 0.9:
        data, note = None, note if note == PHOTO_PNG else "Already compact"
    if data is None:
        fmt, suffix = src.format, source.suffix
    else:
        same = source.suffix.lower() in (".jpg", ".jpeg", ".jpe", ".jfif") and fmt == "JPEG"
        suffix = source.suffix if same or source.suffix.lower() == SUFFIX[fmt] else SUFFIX[fmt]
    replace = Path(replace) if replace else None
    path = claim_path(folder, source.stem, suffix, replace)
    try:
        _write(path, source, data, str(os.getpid()))
    except OSError as e:
        raise ImageError(f"Can't write to the output folder: {e.strerror or e}") from e
    if replace and replace != path and replace.parent == folder:
        replace.unlink(missing_ok=True)
    return Result(original, original if data is None else len(data), str(path), data is None, note)
