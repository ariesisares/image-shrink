"""Command line front end, handy for scripts and scheduled jobs."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
import time
from pathlib import Path

from .engine import LEVELS, Settings
from .files import destination, find_images
from .worker import Batch, Task


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # old consoles lack many characters
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="imgshrink", description="Shrink images and folders locally.")
    p.add_argument("paths", nargs="+", type=Path, help="images or folders")
    p.add_argument("-l", "--level", choices=LEVELS, default="balanced")
    p.add_argument("-t", "--target-kb", type=float, help="largest size per image, in KB")
    p.add_argument("-f", "--format", choices=["keep", "jpeg", "webp", "avif"], default="keep")
    p.add_argument("-m", "--max-edge", type=int, help="shrink so the longest side is at most this")
    p.add_argument("-o", "--out-dir", type=Path, help="default: a new folder beside the originals")
    p.add_argument("--strip", action="store_true", help="remove date, camera and location")
    p.add_argument("-q", "--quiet", action="store_true", help="print only problems and the total")
    a = p.parse_args(argv)
    settings = Settings(a.level, int(a.target_kb * 1000) if a.target_kb else None,
                        a.format if a.format == "keep" else a.format.upper(), a.max_edge, not a.strip)
    found = []
    for path in a.paths:
        path = path.resolve()
        matches = sorted(path.parent.glob(path.name)) if "*" in path.name else [path]
        for m in matches:
            found += find_images(m)
    if not found:
        print("No images found", file=sys.stderr)
        return 1
    tasks = [Task(i, f, destination(f, root, a.out_dir and a.out_dir.resolve()))
             for i, (f, root) in enumerate(dict(found).items())]
    batch, before, after, failed = Batch(tasks, settings), 0, 0, 0
    while not batch.finished:
        for kind, i, *data in batch.poll():
            name = tasks[i].source.name
            if kind == "error":
                failed += 1
                print(f"{name}: {data[0]}", file=sys.stderr)
            elif kind == "done":
                r = data[0]
                before, after = before + r.original_size, after + r.new_size
                if not a.quiet:
                    print(f"{name}: {r.original_size/1000:,.0f} KB -> {r.new_size/1000:,.0f} KB"
                          + (f"  ({r.note})" if r.note else ""))
        time.sleep(0.02)
    if before:
        print(f"{len(tasks) - failed} images: {before/1e6:.1f} MB -> {after/1e6:.1f} MB "
              f"({100 * (after / before - 1):+.0f}%)")
    return 1 if failed else 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
