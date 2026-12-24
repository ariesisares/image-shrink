import os
import time

import pictures
import pytest

from imgshrink import worker
from imgshrink.engine import Settings
from imgshrink.files import destination, find_images
from imgshrink.worker import Batch, Task


def drain(batch, seconds=60):
    out, end = [], time.monotonic() + seconds
    while not batch.finished:
        assert time.monotonic() < end, "timed out"
        out += batch.poll()
        time.sleep(0.01)
    return out


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Holiday"
    (root / "day 1").mkdir(parents=True)
    (root / "Compressed").mkdir()
    (root / ".hidden").mkdir()
    for i in range(6):
        pictures.photo(700 + i, 500).save(root / f"{i}.jpg", quality=95)
        pictures.photo(600, 400 + i).save(root / "day 1" / f"{i}.jpg", quality=95)
    pictures.graphic(300, 200).save(root / "Compressed" / "old.png")
    pictures.graphic(300, 200).save(root / ".hidden" / "x.png")
    (root / "notes.txt").write_text("not an image")
    (root / "broken.png").write_bytes(b"nope")
    return root


def tasks_for(root, out=None):
    return [Task(i, f, destination(f, r, out)) for i, (f, r) in enumerate(find_images(root))]


def test_folder_is_mirrored(folder, tmp_path):
    tasks = tasks_for(folder)
    assert len(tasks) == 13
    got = drain(Batch(tasks, Settings()))
    assert sum(m[0] == "done" for m in got) == 12 and sum(m[0] == "error" for m in got) == 1
    out = tmp_path / "Holiday compressed"
    names = sorted(str(p.relative_to(out)).replace("\\", "/") for p in out.rglob("*") if p.is_file())
    assert names == sorted([f"{i}.jpg" for i in range(6)] + [f"day 1/{i}.jpg" for i in range(6)])


def test_loose_files_and_chosen_folder(folder, tmp_path):
    f = folder / "1.jpg"
    assert find_images(f) == [(f, None)] and find_images(folder / "notes.txt") == []
    assert destination(f, None, None) == folder / "Compressed"
    assert destination(f, None, tmp_path) == tmp_path
    assert destination(folder / "day 1" / "1.jpg", folder, tmp_path / "o") == tmp_path / "o/Holiday/day 1"


def test_same_name_different_type_both_survive(tmp_path):
    pictures.photo(500, 400).save(tmp_path / "a.jpg", quality=95)
    pictures.graphic(500, 400).save(tmp_path / "a.png", compress_level=0)
    drain(Batch(tasks_for(tmp_path / "a.jpg") + [Task(9, tmp_path / "a.png", tmp_path / "Compressed")],
                Settings(format="WEBP")))
    assert sorted(p.name for p in (tmp_path / "Compressed").iterdir()) == ["a-2.webp", "a.webp"]


def test_cancel_leaves_only_whole_files(tmp_path):
    from PIL import Image
    root = tmp_path / "in"
    root.mkdir()
    for i in range(40):
        pictures.photo(1500, 1000).save(root / f"{i}.jpg", quality=95)
    batch = Batch(tasks_for(root), Settings(format="AVIF"))
    done, end = 0, time.monotonic() + 40
    while done < 3 and time.monotonic() < end:
        done += sum(m[0] == "done" for m in batch.poll())
        time.sleep(0.01)
    batch.cancel()
    drain(batch, 20)
    files = list((tmp_path / "in compressed").iterdir())
    assert 3 <= len(files) < 40
    for f in files:
        Image.open(f).load()


def _crashing_run(conn, cancel, tasks, settings, workers):
    """Stands in for a decoder that brings the whole process down."""
    if workers == 1:
        for t in tasks:
            conn.send(("start", t.id))
            if t.source.name == "3.jpg":
                os._exit(3)
            conn.send(("done", t.id, None))
        conn.send(("finished",))
        return
    bad = any(t.source.name == "3.jpg" for t in tasks)
    for t in tasks:
        conn.send(("start", t.id))
    if bad:
        time.sleep(0.2)
        os._exit(3)
    for t in tasks:
        conn.send(("done", t.id, None))
    conn.send(("finished",))


def test_a_crash_costs_only_the_culprit(folder, monkeypatch):
    monkeypatch.setattr(worker, "_run", _crashing_run)
    tasks = tasks_for(folder)[:6]
    assert any(t.source.name == "3.jpg" for t in tasks)
    got = drain(Batch(tasks, Settings()))
    errors = [tasks[m[1]].source.name for m in got if m[0] == "error"]
    assert errors == ["3.jpg"] and sum(m[0] == "done" for m in got) == 5
