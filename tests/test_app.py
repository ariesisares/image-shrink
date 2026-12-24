import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pictures
import pytest
from PySide6.QtCore import QSettings

from imgshrink.app import App, Window, prepare
from imgshrink.compare import CompareWindow


@pytest.fixture(scope="session")
def app():
    a = App.instance() or App([])
    prepare(a)
    return a


@pytest.fixture
def window(app, tmp_path):
    w = Window(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    w.show()
    yield w
    w.close()


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Trip"
    (root / "a").mkdir(parents=True)
    for i in range(5):
        pictures.photo(900, 600).save(root / f"{i}.jpg", quality=96)
    pictures.graphic(600, 400).save(root / "a" / "chart.png", compress_level=1)
    (root / "a" / "bad.jpg").write_bytes(b"nope")
    return root


def wait(app, until, seconds=40):
    end = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < end, "timed out"
        app.processEvents()
        time.sleep(0.01)


def test_whole_folder_then_again_with_other_settings(app, window, folder, tmp_path):
    window.add_paths([folder])
    assert window.go.text() == "Compress 7 images"
    window.cards["balanced"].radio.setChecked(True)
    window.go.click()
    assert window.go.text() == "Stop" and not window.options.isEnabled()
    wait(app, lambda: window.batch is None)
    assert [i.state for i in window.model.rows].count("done") == 6
    assert "saved" in window.total.text() and "1 failed" in window.total.text()
    out = tmp_path / "Trip compressed"
    assert (out / "a" / "chart.png").exists() and not window.go.isEnabled()

    window.format.setCurrentIndex(window.format.findData("WEBP"))
    assert window.go.isEnabled()
    window.go.click()
    wait(app, lambda: window.batch is None)
    names = {p.name for p in out.rglob("*") if p.is_file()}
    assert names == {f"{i}.webp" for i in range(5)} | {"chart.webp"}, "older copies are replaced"

    window.add_paths([tmp_path])
    assert len(window.model.rows) == 7, "our own output is not picked up again"


def test_compare_window(app, window, folder):
    window.add_paths([folder / "1.jpg"])
    assert not window.compare.isEnabled()
    window.edge.setCurrentIndex(window.edge.findData(800))
    window.go.click()
    wait(app, lambda: window.batch is None)
    window.list.setCurrentIndex(window.model.index(0))
    assert window.compare.isEnabled()
    window.compare.click()
    w = window.findChildren(CompareWindow)[-1]
    wait(app, lambda: w.view.a is not None)
    assert w.view.a.size() == w.view.b.size()
    w.view.set_actual(True)
    assert not w.grab().isNull()
    w.close()


def test_stop(app, window, tmp_path):
    root = tmp_path / "many"
    root.mkdir()
    for i in range(40):
        pictures.photo(1500, 1000).save(root / f"{i}.jpg", quality=95)
    window.format.setCurrentIndex(window.format.findData("AVIF"))
    window.add_paths([root])
    window.go.click()
    wait(app, lambda: window.batch_done >= 1)
    window.go.click()
    wait(app, lambda: window.batch is None)
    states = {i.state for i in window.model.rows}
    assert states == {"done", "waiting"} and window.go.isEnabled()
    assert all(p.stat().st_size and p.suffix == ".avif" for p in Path(tmp_path / "many compressed").iterdir())


def test_remove_and_settings_are_remembered(app, window, folder, tmp_path):
    window.add_paths([folder])
    window.list.setCurrentIndex(window.model.index(0))
    window.remove.click()
    assert len(window.model.rows) == 6
    window.target.setValue(250)
    window.keep.setChecked(False)
    window.close()
    again = Window(window.settings)
    s = again.current_settings()
    assert s.target_bytes == 250_000 and not s.keep_details
    again.close()


def test_starts_with_a_one_megabyte_limit(app, tmp_path):
    old = QSettings(str(tmp_path / "old.ini"), QSettings.Format.IniFormat)
    old.setValue("level", "balanced")
    old.setValue("target_kb", 500)
    w = Window(old)
    assert w.current_settings().target_bytes == 1_000_000
    w.cards["strong"].radio.setChecked(True)
    w.close()
    again = Window(old)
    assert again.level() == "strong", "choices made since then are kept"
    again.close()
