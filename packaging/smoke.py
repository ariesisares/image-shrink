"""Check that the packaged app can read and write every format it promises."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).parent.parent
sys.path.insert(0, str(root / "tests"))
import pictures  # noqa: E402
from PIL import Image  # noqa: E402

exe = sys.argv[1]
with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp, "in")
    src.mkdir()
    pictures.photo(900, 600).save(src / "photo.jpg", quality=95)
    pictures.logo().save(src / "logo.png")
    shutil.copy(root / "tests/sample.heic", src / "phone.heic")
    for fmt, expected in (("keep", {".jpg", ".png"}), ("webp", {".webp"}), ("avif", {".avif"})):
        out = Path(tmp, fmt)
        subprocess.run([exe, "--cli", str(src), "-f", fmt, "-m", "800", "-o", str(out)],
                       check=True, timeout=120)
        made = [p for p in out.rglob("*") if p.is_file()]
        assert len(made) == 3 and {p.suffix for p in made} == expected, made
        for p in made:
            Image.open(p).load()
        print(fmt, "ok", sum(p.stat().st_size for p in made), "bytes")
