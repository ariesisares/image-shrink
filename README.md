# Image Shrink

A desktop app for Windows and macOS that makes whole folders of images much
smaller. It works offline and never changes the originals.

## Install

Download the file for your computer from the
[Releases page](https://github.com/ariesisares/image-shrink/releases).

**macOS 15 or later, on Apple silicon (M1 or later)**

1. Download the `.dmg`.
2. Open it and drag Image Shrink onto Applications.
3. The app is not signed by Apple, so the first launch is blocked. Click *Done*,
   then open System Settings, *Privacy & Security*, and choose *Open Anyway*.
   This is needed once.

**Windows:** unzip the download to a normal folder such as Documents and open
`Image Shrink.exe`. If SmartScreen warns the first time, choose *More info*, then
*Run anyway*.

**From source, on either:** `uv run imgshrink-app`

On Windows, keep the source in a folder with a short path. Very long paths stop
Python's libraries from loading.

## Use

Drop images or folders on the window and press *Compress*. Subfolders are included.

- A folder called `Trip` gives a new folder `Trip compressed` beside it, with the
  same layout. Single images go to a folder called `Compressed`.
- Images that can't get meaningfully smaller are copied unchanged, so the new
  folder is a complete set.
- Select a finished image and press *Compare* to see before and after.

| Setting | What it does |
|---|---|
| Light, Balanced, Strong | How closely the result must match the original |
| Fit to size | Largest file size per image. The app starts with this, at 1000 KB (1 MB) |
| Format | Keep each format, or convert to JPEG, WebP or AVIF |
| Longest side | Scales large images down. Never enlarges |
| Keep date, camera and location | Turn off to remove these before sharing |

Reads JPEG, PNG, WebP, AVIF, HEIC, GIF, BMP, TIFF and JPEG 2000. With *Same as
original*, HEIC and JPEG 2000 become JPEG, and TIFF and BMP become JPEG or PNG
depending on their content.

## Fit to size

Every image comes out at or under the size you enter. Quality and dimensions are
chosen together: a 12-megapixel photo usually keeps all its pixels at 1 MB, and a
larger one is scaled down only when that looks better than a lower quality. Images
already under the limit are copied unchanged.

With *Same as original*, a PNG that can't fit becomes a JPEG, or a WebP if it is
transparent, and an animated GIF becomes an animated WebP. The list says when this
happened.

## How it works

The right quality differs from picture to picture, so there is no fixed setting.
For each image it tries several qualities on samples of the picture, measures how
similar each result looks, and keeps the lowest one that passes. PNGs are reduced
to 256 well-chosen colours when that passes the same kind of check, and are packed
losslessly otherwise. Every result is opened again and compared before it is saved.

Images it already compressed are recognised and not degraded a second time.

## Limits

- With Light, Balanced and Strong, animations are compressed only when saving as WebP.
- Multi-page TIFF is not supported. 16-bit greyscale becomes 8-bit.
- Live Photo video, HDR gain maps and depth data are not kept.
- Transparent images are saved as PNG when JPEG is chosen.

## Command line

    uv run imgshrink Photos --level strong
    uv run imgshrink *.png --format webp --max-edge 1920 --out-dir small

The packaged app accepts the same options after `--cli`.

## Development

    uv run pytest -n auto

Every push to `main` is tested and built on Windows and macOS. To publish a new
version, update the number in `pyproject.toml` and `src/imgshrink/__init__.py`,
then push a tag such as `v1.0.1`. To build by hand, use `packaging/build_macos.sh`
or `packaging/build_windows.ps1`.

`engine.py` compresses one image, `look.py` measures similarity, `palette.py`
picks colours, `worker.py` runs the batch in a separate process and `app.py` is
the window. Libraries: Pillow (MIT-CMU), pi-heif (BSD, with LGPL libheif and
libde265), oxipng (MIT), mozjpeg (BSD), NumPy (BSD) and Qt for Python (LGPL-3.0).
