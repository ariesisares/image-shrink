import os
from pathlib import Path

import numpy as np
import pictures
import pytest
from PIL import Image, ImageCms, ImageOps

from imgshrink import look
from imgshrink.engine import ImageError, Settings, _jpeg_quality, compress
from imgshrink.palette import reduce_colours


def shot(path, im, **kw):
    im.save(path, **kw)
    return path


def alike(a, b):
    x, y = (ImageOps.exif_transpose(Image.open(p)).convert("RGBA") for p in (a, b))
    assert x.size == y.size
    return look.similarity(x, y)


def run(src, tmp_path, **kw):
    before = src.read_bytes()
    r = compress(src, tmp_path / "out", Settings(**kw))
    assert src.read_bytes() == before, "the original must never change"
    return r


@pytest.fixture
def jpg(tmp_path):
    return shot(tmp_path / "a.jpg", pictures.photo(), quality=96, subsampling=0)


@pytest.mark.parametrize("fmt,ext", [("keep", ".jpg"), ("WEBP", ".webp"), ("AVIF", ".avif")])
def test_levels_are_ordered_and_look_right(jpg, tmp_path, fmt, ext):
    sizes = []
    for level, floor in (("light", 0.95), ("balanced", 0.9), ("strong", 0.83)):
        r = run(jpg, tmp_path, level=level, format=fmt)
        assert r.output.endswith(ext) and alike(jpg, r.output) > floor
        sizes.append(r.new_size)
    assert sizes == sorted(sizes, reverse=True) and sizes[1] < r.original_size * 0.45


def test_running_twice_does_not_degrade(jpg, tmp_path):
    for fmt in ("keep", "WEBP", "AVIF"):
        first = run(jpg, tmp_path, format=fmt)
        again = compress(first.output, tmp_path / "again", Settings())
        assert again.copied and "Already compressed" in again.note
        assert open(again.output, "rb").read() == open(first.output, "rb").read()


def test_low_quality_jpeg_is_not_inflated(tmp_path):
    src = shot(tmp_path / "a.jpg", pictures.photo(), quality=40)
    r = run(src, tmp_path, level="light")
    assert r.copied and r.new_size == r.original_size


def test_quality_estimate():
    import io
    for q in (30, 60, 85, 95):
        b = io.BytesIO()
        pictures.photo(300, 200).save(b, "JPEG", quality=q)
        assert abs(_jpeg_quality(Image.open(b)) - q) <= 2


def test_png_graphic_is_exact(tmp_path):
    im = pictures.graphic()
    src = shot(tmp_path / "a.png", im, compress_level=1)
    r = run(src, tmp_path)
    assert r.new_size < r.original_size * 0.6
    assert Image.open(r.output).convert("RGB").tobytes() == im.tobytes()


def test_png_with_soft_transparency(tmp_path):
    src = shot(tmp_path / "a.png", pictures.logo())
    r = run(src, tmp_path)
    out = Image.open(r.output)
    assert r.output.endswith(".png") and r.new_size < r.original_size * 0.5
    a, b = Image.open(src).getchannel("A"), out.convert("RGBA").getchannel("A")
    assert b.getpixel((0, 0)) == 0 and b.getpixel((450, 350)) == 255
    assert look.similarity(a, b) > 0.9
    x, y = (Image.open(p).convert("RGBA") for p in (src, r.output))
    assert look.similarity(x, y, soften=True) > 0.94


def test_colour_reduction_has_no_stray_dots():
    for im in (pictures.logo(), pictures.photo(900, 700)):
        out = reduce_colours(im).convert(im.mode)
        solid = np.asarray(im.convert("RGBA"))[..., 3] == 255
        off = np.abs(np.asarray(im.convert("RGB"), int) - np.asarray(out.convert("RGB"), int)).max(2)
        assert (off[solid] > 80).mean() < 0.0005


def test_banding_scores_worse_than_dithering():
    im = pictures.logo().convert("RGB")
    banded = im.quantize(64, dither=Image.Dither.NONE)
    dithered = im.quantize(palette=banded, dither=Image.Dither.FLOYDSTEINBERG)
    assert look.similarity(im, dithered, True) > look.similarity(im, banded, True)


def test_transparent_picture_is_never_flattened(tmp_path):
    src = shot(tmp_path / "a.png", pictures.logo())
    r = run(src, tmp_path, format="JPEG")
    assert r.output.endswith(".png") and "transparency" in r.note
    for fmt in ("WEBP", "AVIF"):
        r = run(src, tmp_path, format=fmt)
        assert Image.open(r.output).convert("RGBA").getpixel((0, 0))[3] == 0


def test_photo_png_suggests_a_better_format(tmp_path):
    src = shot(tmp_path / "a.png", pictures.photo(900, 700))
    assert "JPEG or WebP" in run(src, tmp_path, level="light").note
    r = run(src, tmp_path, format="JPEG")
    assert r.output.endswith(".jpg") and r.new_size < r.original_size * 0.25


@pytest.mark.parametrize("orientation", [3, 6, 8, 5])
def test_rotation_is_baked_in(tmp_path, orientation):
    exif = Image.Exif()
    exif[274] = orientation
    src = shot(tmp_path / "a.jpg", pictures.photo(), quality=95, exif=exif)
    for fmt in ("keep", "WEBP"):
        r = run(src, tmp_path, format=fmt, max_edge=900)
        out = Image.open(r.output)
        assert out.getexif().get(274, 1) == 1 and max(out.size) == 900
        want = ImageOps.exif_transpose(Image.open(src)).convert("RGB").resize(out.size)
        assert look.similarity(want, out.convert("RGB")) > 0.85


def with_details():
    exif = Image.Exif()
    exif[272], exif[306] = "Camera X", "2026:01:02 03:04:05"
    exif.get_ifd(34665)[36867] = "2026:01:02 03:04:05"
    exif.get_ifd(34665)[37500] = b"x" * 30_000
    exif.get_ifd(34853).update({1: "N", 2: (51.0, 30.0, 0.0)})
    return exif


@pytest.mark.parametrize("fmt", ["keep", "WEBP", "AVIF"])
def test_photo_details_kept_or_removed(tmp_path, fmt):
    src = shot(tmp_path / "a.jpg", pictures.photo(), quality=95, exif=with_details())
    e = Image.open(run(src, tmp_path, format=fmt).output).getexif()
    assert e[272] == "Camera X" and e.get_ifd(34665)[36867].startswith("2026")
    assert e.get_ifd(34853)[1] == "N" and 37500 not in e.get_ifd(34665)
    e = Image.open(run(src, tmp_path, format=fmt, keep_details=False).output).getexif()
    assert 272 not in e and not e.get_ifd(34853) and not e.get_ifd(34665)


def test_wide_gamut_profile_is_kept(tmp_path):
    # Any non-sRGB RGB profile will do; relabel one so it is not recognised.
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    icc = icc.replace("sRGB".encode("utf-16-be"), "WIDE".encode("utf-16-be")).replace(b"sRGB", b"WIDE")
    src = shot(tmp_path / "a.jpg", pictures.photo(), quality=95, icc_profile=icc)
    assert Image.open(run(src, tmp_path).output).info.get("icc_profile") == icc


def test_cmyk(tmp_path):
    src = shot(tmp_path / "a.jpg", pictures.photo().convert("CMYK"), quality=95)
    r = run(src, tmp_path)
    out = Image.open(r.output)
    assert out.mode == "CMYK" and not r.copied
    assert look.similarity(Image.open(src).convert("RGB"), out.convert("RGB")) > 0.85
    assert Image.open(run(src, tmp_path, format="WEBP").output).mode == "RGB"


@pytest.mark.parametrize("name,kw", [("a.bmp", {}), ("a.tif", {}), ("a.jp2", {})])
def test_other_photo_formats_become_jpeg(tmp_path, name, kw):
    r = run(shot(tmp_path / name, pictures.photo(), **kw), tmp_path)
    assert r.output.endswith(".jpg") and r.new_size < r.original_size * 0.6


@pytest.mark.parametrize("mode", ["1", "L", "LA", "P"])
def test_less_common_modes(tmp_path, mode):
    src = shot(tmp_path / "a.png", pictures.photo(900, 700).convert(mode))
    for fmt in ("keep", "WEBP", "JPEG", "AVIF"):
        assert os.path.getsize(run(src, tmp_path, format=fmt).output)


@pytest.mark.parametrize("fmt", ["keep", "WEBP", "AVIF"])
@pytest.mark.parametrize("limit", [120_000, 15_000])
def test_size_limit(jpg, tmp_path, fmt, limit):
    r = run(jpg, tmp_path, format=fmt, target_bytes=limit)
    assert limit * 0.35 < r.new_size <= limit


def test_size_limit_png(tmp_path):
    src = shot(tmp_path / "a.png", pictures.logo())
    assert run(src, tmp_path, target_bytes=40_000).new_size <= 40_000


def test_resize_never_enlarges(jpg, tmp_path):
    assert max(Image.open(run(jpg, tmp_path, max_edge=1000).output).size) == 1000
    assert max(Image.open(run(jpg, tmp_path, max_edge=5000).output).size) == 1800


def test_animation(tmp_path):
    frames = [pictures.photo(300, 200).rotate(i * 20).quantize(128) for i in range(8)]
    src = tmp_path / "a.gif"
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=80, loop=0)
    r = run(src, tmp_path)
    assert r.copied and "WebP" in r.note and r.output.endswith(".gif")
    r = run(src, tmp_path, format="WEBP")
    assert Image.open(r.output).n_frames == 8 and r.new_size < r.original_size


def test_bad_files(tmp_path):
    whole = shot(tmp_path / "w.jpg", pictures.photo(), quality=90).read_bytes()
    cases = {"empty.jpg": b"", "text.png": b"hello", "cut.jpg": whole[: len(whole) // 3]}
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
        with pytest.raises(ImageError):
            run(tmp_path / name, tmp_path)
    with pytest.raises(ImageError):
        compress(tmp_path / "missing.jpg", tmp_path / "out")
    assert not (tmp_path / "out").exists() or not list((tmp_path / "out").iterdir())


def test_names_dates_and_replacing(jpg, tmp_path):
    os.utime(jpg, (1_600_000_000, 1_600_000_000))
    out = tmp_path / "out"
    out.mkdir()
    (out / "a.jpg").write_bytes(b"someone else's file")
    first = compress(jpg, out, Settings())
    assert first.output.endswith("a-2.jpg") and (out / "a.jpg").read_bytes() == b"someone else's file"
    assert os.path.getmtime(first.output) == 1_600_000_000
    second = compress(jpg, out, Settings(level="strong"), replace=first.output)
    assert second.output == first.output and second.new_size < first.new_size
    third = compress(jpg, out, Settings(format="WEBP"), replace=second.output)
    assert sorted(p.name for p in out.iterdir()) == ["a.jpg", "a.webp"] and third.output.endswith("a.webp")


@pytest.mark.parametrize("level", ["light", "strong"])
def test_details_are_removed_even_when_nothing_is_saved(tmp_path, level):
    src = shot(tmp_path / "a.jpg", pictures.photo(), quality=25, exif=with_details(), comment=b"at home")
    r = run(src, tmp_path, level=level, keep_details=False)
    first = Path(r.output).read_bytes()
    assert b"Camera X" not in first and b"at home" not in first and not r.copied
    assert not Image.open(r.output).getexif().get_ifd(34853)
    # The same goes for our own earlier output, which would otherwise be copied.
    kept = run(src, tmp_path, level="strong", format="WEBP").output
    again = compress(kept, tmp_path / "again", Settings(level, format="WEBP", keep_details=False))
    assert b"Camera X" not in Path(again.output).read_bytes()
    limit = compress(src, tmp_path / "limit", Settings(target_bytes=9_000_000, keep_details=False))
    assert b"Camera X" not in Path(limit.output).read_bytes()


def test_png_text_is_removed(tmp_path):
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text("Author", "Someone")
    src = shot(tmp_path / "a.png", pictures.graphic(60, 40), pnginfo=info)
    assert b"Someone" not in Path(run(src, tmp_path, keep_details=False).output).read_bytes()


def test_slightly_over_the_limit_still_ends_under_it(jpg, tmp_path):
    first = run(jpg, tmp_path, target_bytes=200_000)
    limit = int(first.new_size * 0.97)
    again = compress(first.output, tmp_path / "again", Settings(target_bytes=limit))
    assert os.path.getsize(again.output) <= limit


def test_changing_the_folder_keeps_the_earlier_copy(jpg, tmp_path):
    first = compress(jpg, tmp_path / "one")
    compress(jpg, tmp_path / "two", replace=first.output)
    assert Path(first.output).exists() and (tmp_path / "two" / "a.jpg").exists()


def test_iphone_style_heic(tmp_path):
    src = tmp_path / "IMG_1.heic"
    src.write_bytes((Path(__file__).parent / "sample.heic").read_bytes())
    r = run(src, tmp_path, max_edge=600)
    out = Image.open(r.output)
    assert r.output.endswith(".jpg") and out.size == (400, 600), "turned upright"
    red = out.convert("RGB").getpixel((370, 30))
    assert red[0] > 150 and red[1] < 90, "the red corner ends up top right"
    assert out.getexif()[272] == "Camera X" and out.getexif().get(274, 1) == 1


def noisy(w, h):
    import numpy as np
    a = np.asarray(pictures.photo(w, h), np.float32)
    return Image.fromarray(np.clip(a + np.random.default_rng(2).normal(0, 9, (h, w, 1)), 0, 255).astype(np.uint8))


def test_photo_png_becomes_jpeg_rather_than_tiny(tmp_path):
    src = shot(tmp_path / "a.png", noisy(1600, 1200))
    r = run(src, tmp_path, target_bytes=400_000)
    out = Image.open(r.output)
    assert r.new_size <= 400_000 and out.format == "JPEG" and "JPEG" in r.note
    assert out.width >= 1200


def test_transparent_photo_becomes_webp_and_stays_transparent(tmp_path):
    im = noisy(1400, 1000).convert("RGBA")
    im.paste((0, 0, 0, 0), (0, 0, 300, 300))
    r = run(shot(tmp_path / "a.png", im), tmp_path, target_bytes=300_000)
    out = Image.open(r.output)
    assert r.new_size <= 300_000 and out.format == "WEBP" and out.convert("RGBA").getpixel((40, 40))[3] == 0


def test_screenshot_png_stays_png_under_the_limit(tmp_path):
    src = tmp_path / "a.png"
    pictures.graphic(1600, 1000).save(src, compress_level=0)
    r = run(src, tmp_path, target_bytes=100_000)
    assert r.output.endswith(".png") and r.new_size <= 100_000 and Image.open(r.output).size == (1600, 1000)


def test_fewer_pixels_beat_ruined_ones(tmp_path):
    src = shot(tmp_path / "a.jpg", noisy(3000, 2000), quality=95)
    r = run(src, tmp_path, target_bytes=90_000)
    assert r.new_size <= 90_000 and Image.open(r.output).width < 3000 and "Resized" in r.note
    r = run(src, tmp_path, target_bytes=1_500_000)
    assert r.new_size <= 1_500_000 and Image.open(r.output).width == 3000


@pytest.mark.parametrize("name", ["a.gif", "a.webp"])
def test_animation_fits_the_limit(tmp_path, name):
    frames = [noisy(400, 300).rotate(i * 15) for i in range(8)]
    src = tmp_path / name
    frames[0].save(src, save_all=True, append_images=frames[1:], duration=80, loop=0)
    limit = src.stat().st_size // 12
    r = run(src, tmp_path, target_bytes=limit)
    assert r.new_size <= limit and Image.open(r.output).n_frames == 8 and r.output.endswith(".webp")
    assert run(src, tmp_path, target_bytes=50_000_000).copied


@pytest.mark.parametrize("shift,name", [(8, "a.png"), (8, "a.tif"), (4, "b.tif")])
def test_16_bit_greyscale(tmp_path, shift, name):
    import numpy as np
    grey = pictures.photo(900, 700).convert("L")
    src = tmp_path / name
    Image.fromarray(np.asarray(grey).astype(np.uint16) << shift).save(src)
    out = Image.open(run(src, tmp_path, format="JPEG").output)
    assert abs(out.convert("L").resize((1, 1)).getpixel((0, 0)) - grey.resize((1, 1)).getpixel((0, 0))) < 4


def test_impossible_limit_says_so(jpg, tmp_path):
    r = run(jpg, tmp_path, target_bytes=300)
    assert "smallest" in r.note and r.new_size < 5_000
