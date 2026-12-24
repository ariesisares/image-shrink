"""Finding images and deciding where their compressed copies go."""

from __future__ import annotations

import os
from pathlib import Path

from .engine import EXTENSIONS

OUTPUT_NAME = "Compressed"


def is_output(folder: Path) -> bool:
    return folder.name == OUTPUT_NAME or folder.name.endswith(f" {OUTPUT_NAME.lower()}")


def find_images(path: Path) -> list[tuple[Path, Path | None]]:
    """(image, dropped folder or None) for a file or a whole folder tree."""
    if path.is_file():
        return [(path, None)] if path.suffix.lower() in EXTENSIONS else []
    found = []
    for base, dirs, names in os.walk(path):
        here = Path(base)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not is_output(here / d))
        found += [(here / n, path) for n in sorted(names)
                  if not n.startswith(".") and Path(n).suffix.lower() in EXTENSIONS]
    return found


def destination(image: Path, root: Path | None, out_dir: Path | None) -> Path:
    """Dropped folders are mirrored; loose files share one folder."""
    if root is None:
        return out_dir or image.parent / OUTPUT_NAME
    name = root.name or "Images"  # the top of a drive has no name
    base = out_dir / name if out_dir else root.parent / f"{name} {OUTPUT_NAME.lower()}"
    if root == root.parent and not out_dir:
        base = root / OUTPUT_NAME
    return base / image.parent.relative_to(root)
