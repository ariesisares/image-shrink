"""Before and after, side by side under a movable divider."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import engine  # noqa: F401  (registers the HEIC reader)
from .theme import change_text, size_text, theme

MAX_PIXELS = 40_000_000


def load_image(path: Path, size: tuple[int, int] | None = None) -> QImage:
    im = Image.open(io.BytesIO(Path(path).read_bytes()))
    if im.format != "HEIF":
        im = ImageOps.exif_transpose(im)
    im = im.convert("RGBA")
    if im.width * im.height > MAX_PIXELS and not size:
        k = (MAX_PIXELS / (im.width * im.height)) ** 0.5
        im = im.resize((int(im.width * k), int(im.height * k)), Image.Resampling.BOX)
    if size and im.size != size:
        im = im.resize(size, Image.Resampling.BICUBIC)
    return QImage(im.tobytes(), *im.size, im.width * 4, QImage.Format.Format_RGBA8888).copy()


class _Signals(QObject):
    ready = Signal(object, object)
    failed = Signal()


class _Loader(QRunnable):
    def __init__(self, before: Path, after: Path):
        super().__init__()
        self.paths, self.signals = (before, after), _Signals()

    def run(self):
        try:
            a = load_image(self.paths[0])
            self.signals.ready.emit(a, load_image(self.paths[1], (a.width(), a.height())))
        except Exception:
            self.signals.failed.emit()


class _View(QWidget):
    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Before and after. Use the arrow keys to move the divider")
        self.a = self.b = None
        self.message = "Loading…"
        self.actual, self.split, self.offset, self.grab_at = False, 0.5, QPointF(0, 0), None

    def set_images(self, a: QImage, b: QImage) -> None:
        self.a, self.b = QPixmap.fromImage(a), QPixmap.fromImage(b)
        self.update()

    def set_actual(self, on: bool) -> None:
        self.actual, self.offset = on, QPointF(0, 0)
        self.setCursor(Qt.CursorShape.OpenHandCursor if on else Qt.CursorShape.SplitHCursor)
        self.update()

    def _target(self) -> QRectF:
        w, h = self.a.width(), self.a.height()
        fit = min(self.width() / w, self.height() / h, 1.0)
        k = 1 / self.devicePixelRatioF() if self.actual else fit
        w, h = w * k, h * k
        lim_x, lim_y = max(0, (w - self.width()) / 2), max(0, (h - self.height()) / 2)
        self.offset = QPointF(max(-lim_x, min(lim_x, self.offset.x())),
                              max(-lim_y, min(lim_y, self.offset.y())))
        return QRectF((self.width() - w) / 2 + self.offset.x(),
                      (self.height() - h) / 2 + self.offset.y(), w, h)

    def paintEvent(self, _):
        c, p = theme(), QPainter(self)
        if not self.a:
            p.setPen(QColor(c["muted"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not self.actual)
        target, x = self._target(), self.width() * self.split
        for pix, left, width in ((self.a, 0.0, x), (self.b, x, self.width() - x)):
            p.setClipRect(QRectF(left, 0, width, self.height()))
            p.fillRect(target, QColor("#FFFFFF"))  # shows through transparency
            p.drawPixmap(target, pix, QRectF(pix.rect()))
        p.setClipping(False)
        p.fillRect(QRectF(x - 1.5, 0, 3, self.height()), QColor(c["accent"]))

    def mousePressEvent(self, e):
        self.grab_at = e.position() - self.offset

    def mouseReleaseEvent(self, _):
        self.grab_at = None

    def mouseMoveEvent(self, e):
        if self.actual and self.grab_at is not None:
            self.offset = e.position() - self.grab_at
        else:
            self.split = max(0.0, min(1.0, e.position().x() / max(1, self.width())))
        self.update()

    def keyPressEvent(self, e):
        step = {Qt.Key.Key_Left: -0.05, Qt.Key.Key_Right: 0.05}.get(e.key())
        if step is None:
            return super().keyPressEvent(e)
        self.split = max(0.0, min(1.0, self.split + step))
        self.update()


class CompareWindow(QWidget):
    def __init__(self, before: Path, result, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.setObjectName("compare")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle(f"Compare {before.name}")
        self.resize(1000, 720)
        self.view = _View()
        zoom = QPushButton("Actual size", checkable=True)
        zoom.setToolTip("Show every pixel. Drag to move around")
        zoom.toggled.connect(self.view.set_actual)
        change = change_text(result.original_size, result.new_size)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(f"Original, {size_text(result.original_size)}"), 1)
        bar.addWidget(zoom)
        right = QLabel(f"Compressed, {size_text(result.new_size)} ({change})")
        right.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        bar.addWidget(right, 1)
        box = QVBoxLayout(self)
        box.addLayout(bar)
        box.addWidget(self.view, 1)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)

        self._loader = _Loader(before, Path(result.output))
        self._loader.setAutoDelete(False)
        self._loader.signals.ready.connect(self.view.set_images)
        self._loader.signals.failed.connect(self._failed)
        QThreadPool.globalInstance().start(self._loader)
        self.view.set_actual(False)
        self.view.setFocus()

    def _failed(self) -> None:
        self.view.message = "One of the two files was moved, deleted or can't be shown"
        self.view.update()
