"""Desktop window."""

from __future__ import annotations

import multiprocessing
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QEvent, QModelIndex, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QListView, QMainWindow, QPushButton, QRadioButton, QSpinBox, QStackedWidget, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .compare import CompareWindow
from .engine import EXTENSIONS, Result, Settings
from .files import OUTPUT_NAME, destination, find_images
from .theme import HERE, change_text, size_text, stylesheet, theme
from .worker import Batch, Task

APP_NAME = "Image Shrink"

LEVELS = [
    ("light", "Light", "Very close to the original.\nGood for printing."),
    ("balanced", "Balanced", "Changes are hard to see.\nGood for most uses."),
    ("strong", "Strong", "Smallest of the three.\nFine detail gets softer."),
]
FORMATS = [("Same as original", "keep"), ("JPEG", "JPEG"), ("WebP, smaller", "WEBP"),
           ("AVIF, smallest", "AVIF")]
EDGES = [("Original size", 0), ("3840 px (4K)", 3840), ("2560 px", 2560),
         ("1920 px (Full HD)", 1920), ("1280 px", 1280), ("800 px", 800)]


def set_property(w: QWidget, name: str, value) -> None:
    w.setProperty(name, value)
    w.style().unpolish(w)
    w.style().polish(w)


def reveal(path: str) -> None:
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{Path(path)}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", str(Path(path).parent)])


@dataclass
class Item:
    path: Path
    root: Path | None
    size: int
    state: str = "waiting"  # waiting, queued, working, done, failed
    result: Result | None = None
    error: str = ""
    attempted: tuple | None = None  # settings of the last finished run

    @property
    def place(self) -> str:
        if not self.root:
            return ""
        return str(self.path.parent.relative_to(self.root.parent))

    def describe(self) -> str:
        if self.state == "failed":
            return self.error
        if self.state == "working":
            return "Compressing"
        if self.state == "done":
            r = self.result
            if r.copied:
                return f"{r.note}. Original copied" if r.note else "Original copied"
            return r.note or self.place
        return self.place


class Items(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.rows: list[Item] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        item = self.rows[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            parts = [item.path.name, size_text(item.size)]
            if item.state == "done":
                parts.append(f"now {size_text(item.result.new_size)}")
            return ", ".join(p for p in (*parts, item.describe()) if p)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(p for p in (str(item.path), item.describe()) if p)
        return None

    def touch(self, row: int) -> None:
        i = self.index(row)
        self.dataChanged.emit(i, i)

    def add(self, items: list[Item]) -> None:
        if items:
            self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(items) - 1)
            self.rows += items
            self.endInsertRows()

    def remove(self, rows: list[int]) -> None:
        self.beginResetModel()
        gone = set(rows)
        self.rows = [r for i, r in enumerate(self.rows) if i not in gone]
        self.endResetModel()


class RowPainter(QStyledItemDelegate):
    """Name on the left; size bar, sizes and saving on the right."""

    BAR, SIZES, CHANGE = 150, 150, 74

    def sizeHint(self, option, index):
        return QSize(200, 52)

    def paint(self, p: QPainter, option, index):
        c, item = theme(), index.model().rows[index.row()]
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            p.fillRect(r, QColor(c["soft"]))
        p.fillRect(r.left() + 20, r.bottom(), r.width() - 40, 1, QColor(c["line"]))
        left, right = r.left() + 20, r.right() - 20
        change_x = right - self.CHANGE
        sizes_x = change_x - self.SIZES
        bar_x = sizes_x - self.BAR - 14

        font = option.font
        bold = type(font)(font)
        bold.setWeight(bold.Weight.DemiBold)
        note, width = item.describe(), bar_x - left - 20
        middle = Qt.AlignmentFlag.AlignVCenter
        p.setFont(bold)
        p.setPen(QColor(c["text"]))
        box = QRectF(left, r.top() + (7 if note else 0), width, 19 if note else r.height())
        p.drawText(box, middle, p.fontMetrics().elidedText(
            item.path.name, Qt.TextElideMode.ElideMiddle, int(width)))
        p.setFont(font)
        if note:
            p.setPen(QColor(c["error"] if item.state == "failed" else c["muted"]))
            p.drawText(QRectF(left, r.top() + 26, width, 18), middle, p.fontMetrics().elidedText(
                note, Qt.TextElideMode.ElideRight, int(width)))

        done = item.state == "done"
        if done or item.state == "working":
            bar = QRectF(bar_x, r.center().y() - 3, self.BAR, 7)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["track"]))
            p.drawRoundedRect(bar, 3.5, 3.5)
            if done:
                share = min(1.0, item.result.new_size / max(1, item.result.original_size))
                bar.setWidth(max(7.0, self.BAR * share))
                p.setBrush(QColor(c["accent"]))
                p.drawRoundedRect(bar, 3.5, 3.5)
        p.setPen(QColor(c["muted"]))
        text = size_text(item.size)
        if done and not item.result.copied:
            text += f" → {size_text(item.result.new_size)}"
        p.drawText(QRectF(sizes_x, r.top(), self.SIZES, r.height()),
                   middle | Qt.AlignmentFlag.AlignRight, text)
        if done and not item.result.copied:
            bold.setPixelSize(16)
            p.setFont(bold)
            p.setPen(QColor(c["accent"]))
            p.drawText(QRectF(change_x, r.top(), self.CHANGE, r.height()),
                       middle | Qt.AlignmentFlag.AlignRight,
                       change_text(item.result.original_size, item.result.new_size))
        p.restore()


class ProgressLine(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(3)
        self.fraction = 0.0

    def set(self, fraction: float) -> None:
        self.fraction = fraction
        self.update()

    def paintEvent(self, _):
        if self.fraction:
            p, r = QPainter(self), QRectF(self.rect())
            r.setWidth(r.width() * self.fraction)
            p.fillRect(r, QColor(theme()["accent"]))


class LevelCard(QFrame):
    """A radio button with a description; the whole card is clickable."""

    def __init__(self, title: str, body: QWidget):
        super().__init__(objectName="level")
        self.radio = QRadioButton(title)
        self.radio.toggled.connect(lambda on: set_property(self, "on", on))
        self.radio.installEventFilter(self)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(4)
        box.addWidget(self.radio)
        box.addWidget(body)
        box.addStretch()

    def eventFilter(self, obj, e):
        if e.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            by_key = e.type() == QEvent.Type.FocusIn and e.reason() in (
                Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            set_property(self, "focus", by_key)
        return False

    def mousePressEvent(self, _):
        self.radio.setChecked(True)


class Window(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(900, 700)
        self.setMinimumSize(780, 520)
        self.settings = settings or QSettings(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, "ImageShrink", "ImageShrink")
        self.model = Items()
        self.batch: Batch | None = None
        self.batch_total = self.batch_done = 0
        self.out_dir: Path | None = None
        self._build()
        self._restore()
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self._poll)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._restyle)
        QShortcut(QKeySequence.StandardKey.Open, self, self.choose_files)
        QShortcut(QKeySequence.StandardKey.Delete, self.list, self.remove_selected)
        self._restyle()
        self._refresh()

    # ---- layout

    def _build(self) -> None:
        self.drop = QFrame(objectName="drop")
        title = QLabel("Drop images or folders here", objectName="dropTitle")
        note = QLabel("Everything stays on this computer. Originals are never changed.",
                      objectName="muted")
        d = QVBoxLayout(self.drop)
        d.setSpacing(12)
        d.addStretch()
        for w in (title, note):
            d.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for text, slot in (("Choose files…", self.choose_files), ("Choose folder…", self.choose_images_folder)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        buttons.addStretch()
        d.addLayout(buttons)
        d.addStretch()
        empty = QWidget(objectName="page")
        e = QVBoxLayout(empty)
        e.setContentsMargins(20, 20, 20, 20)
        e.addWidget(self.drop)

        self.list = QListView(uniformItemSizes=True, selectionMode=QListView.SelectionMode.ExtendedSelection,
                              verticalScrollMode=QListView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setAccessibleName("Images")
        self.list.setModel(self.model)
        self.list.setItemDelegate(RowPainter(self.list))
        self.list.selectionModel().selectionChanged.connect(self._refresh_actions)
        self.model.modelReset.connect(self._refresh_actions)
        self.list.activated.connect(lambda _: self.compare_selected())
        self.total = QLabel("", objectName="total")
        top = QHBoxLayout()
        top.setContentsMargins(20, 12, 20, 9)
        top.setSpacing(6)
        top.addWidget(self.total, 1)

        def button(text, slot, quiet=False):
            b = QPushButton(text)
            if quiet:
                b.setObjectName("quiet")
            b.clicked.connect(slot)
            top.addWidget(b)
            return b

        self.compare = button("Compare", self.compare_selected, True)
        self.compare.setToolTip("See the original and the compressed image side by side")
        self.show_file = button("Show file", self.reveal_selected, True)
        self.remove = button("Remove", self.remove_selected, True)
        self.clear = button("Clear list", lambda: self.model.remove(range(len(self.model.rows))) or self._refresh(), True)
        self.add_files = button("Add files…", self.choose_files)
        self.add_folder = button("Add folder…", self.choose_images_folder)
        self.progress = ProgressLine()
        filled = QWidget(objectName="page")
        f = QVBoxLayout(filled)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(0)
        f.addLayout(top)
        f.addWidget(self.progress)
        f.addWidget(self.list, 1)
        self.stack = QStackedWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(filled)

        panel = QFrame(objectName="panel")
        p = QVBoxLayout(panel)
        p.setContentsMargins(20, 16, 20, 16)
        p.setSpacing(14)
        self.options = QWidget()
        o = QVBoxLayout(self.options)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(12)
        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.group, self.cards = QButtonGroup(self), {}
        for key, label, text in LEVELS:
            self._card(cards, key, LevelCard(label, QLabel(text, objectName="muted")))
        self.target = QSpinBox(minimum=10, maximum=50_000, singleStep=50, value=1000, suffix=" KB")
        self.target.setToolTip("1000 KB is 1 MB")
        self.target.setAccessibleName("Largest size per image in kilobytes")
        self.target.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(0, 0, 0, 0)
        b.setSpacing(4)
        b.addWidget(QLabel("Largest size per image", objectName="muted"))
        b.addWidget(self.target)
        fit = LevelCard("Fit to size", body)
        self._card(cards, "target", fit)
        self.target.valueChanged.connect(lambda: (fit.radio.setChecked(True), self._refresh()))
        o.addLayout(cards)

        self.format, self.edge = QComboBox(), QComboBox()
        for box, choices in ((self.format, FORMATS), (self.edge, EDGES)):
            for text, value in choices:
                box.addItem(text, value)
            box.currentIndexChanged.connect(self._refresh)
        self.keep = QCheckBox("Keep date, camera and location")
        self.keep.setToolTip("Turn off before sharing photos publicly: many contain where they were taken")
        self.keep.toggled.connect(self._refresh)
        line = QHBoxLayout()
        line.setSpacing(8)
        for text, box in (("Format", self.format), ("Longest side", self.edge)):
            label = QLabel(text, objectName="muted")
            label.setBuddy(box)
            box.setAccessibleName(text)
            line.addWidget(label)
            line.addWidget(box)
            line.addSpacing(12)
        line.addWidget(self.keep)
        line.addStretch()
        o.addLayout(line)
        p.addWidget(self.options)

        self.folder = QPushButton()
        self.folder.clicked.connect(self.choose_output)
        self.same = QPushButton("Reset", objectName="quiet")
        self.same.setAccessibleName("Save beside the originals")
        self.same.clicked.connect(lambda: self._set_output(None))
        self.go = QPushButton(objectName="primary")
        self.go.clicked.connect(self.toggle_run)
        last = QHBoxLayout()
        last.setSpacing(8)
        last.addWidget(QLabel("Save to", objectName="muted"))
        last.addWidget(self.folder)
        last.addWidget(self.same)
        last.addStretch()
        last.addWidget(self.go)
        p.addLayout(last)

        root = QWidget(objectName="page")
        r = QVBoxLayout(root)
        r.setContentsMargins(0, 0, 0, 0)
        r.setSpacing(0)
        r.addWidget(self.stack, 1)
        r.addWidget(panel)
        self.setCentralWidget(root)

    def _card(self, layout, key: str, card: LevelCard) -> None:
        self.cards[key] = card
        self.group.addButton(card.radio)
        card.radio.toggled.connect(self._refresh)
        layout.addWidget(card, 1)

    def _restyle(self, *_) -> None:
        QApplication.instance().setStyleSheet(stylesheet(theme()))

    # ---- settings

    def _restore(self) -> None:
        s = self.settings
        # Version 1.1 made a 1 MB limit the starting point; later choices are kept.
        current = int(s.value("settings_version", 1)) >= 2
        self.target.setValue(int(s.value("target_kb", 1000)) if current else 1000)
        level = s.value("level", "target") if current else "target"
        self.cards.get(level, self.cards["target"]).radio.setChecked(True)
        self.format.setCurrentIndex(max(0, self.format.findData(s.value("format", "keep"))))
        self.edge.setCurrentIndex(max(0, self.edge.findData(int(s.value("edge", 0)))))
        self.keep.setChecked(s.value("keep_details", "true") in (True, "true"))
        saved = s.value("folder", "")
        self._set_output(Path(saved) if saved and Path(saved).is_dir() else None)

    def _save(self) -> None:
        s = self.settings
        s.setValue("settings_version", 2)
        s.setValue("level", self.level())
        s.setValue("target_kb", self.target.value())
        s.setValue("format", self.format.currentData())
        s.setValue("edge", self.edge.currentData())
        s.setValue("keep_details", self.keep.isChecked())
        s.setValue("folder", str(self.out_dir or ""))

    def level(self) -> str:
        return next(k for k, c in self.cards.items() if c.radio.isChecked())

    def current_settings(self) -> Settings:
        level = self.level()
        fit = level == "target"
        return Settings("balanced" if fit else level, self.target.value() * 1000 if fit else None,
                        self.format.currentData(), self.edge.currentData() or None, self.keep.isChecked())

    def _signature(self) -> tuple:
        return self.current_settings(), self.out_dir

    def _set_output(self, folder: Path | None) -> None:
        self.out_dir = folder
        text = (folder.name or str(folder)) if folder else "New folder beside the originals"
        self.folder.setText(self.folder.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 260))
        self.folder.setToolTip(str(folder) if folder else
                               f"Single images go to a folder called {OUTPUT_NAME}. "
                               "Folders get a copy with the same layout")
        self.same.setVisible(folder is not None)
        if hasattr(self, "timer"):
            self._refresh()

    def choose_output(self) -> None:
        picked = QFileDialog.getExistingDirectory(self, "Save compressed images to", str(self.out_dir or ""))
        if picked:
            self._set_output(Path(picked))

    # ---- images

    def choose_files(self) -> None:
        if self.batch:
            return
        kinds = " ".join(f"*{e}" for e in sorted(EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(
            self, "Choose images", self.settings.value("last_dir", ""), f"Images ({kinds})")
        if files:
            self.settings.setValue("last_dir", str(Path(files[0]).parent))
            self.add_paths(map(Path, files))

    def choose_images_folder(self) -> None:
        if self.batch:
            return
        picked = QFileDialog.getExistingDirectory(self, "Choose a folder of images",
                                                  self.settings.value("last_dir", ""))
        if picked:
            self.settings.setValue("last_dir", picked)
            self.add_paths([Path(picked)])

    def add_paths(self, paths) -> None:
        known, new = {i.path for i in self.model.rows}, []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for path in paths:
                for image, root in find_images(path.resolve()):
                    if image in known:
                        continue
                    known.add(image)
                    try:
                        new.append(Item(image, root, image.stat().st_size))
                    except OSError:
                        continue
        finally:
            QApplication.restoreOverrideCursor()
        self.model.add(new)
        self._refresh()

    def selected(self) -> list[int]:
        return sorted(i.row() for i in self.list.selectionModel().selectedRows())

    def remove_selected(self) -> None:
        if not self.batch:
            self.model.remove(self.selected())
            self._refresh()

    def _finished_selection(self) -> Item | None:
        rows = self.selected()
        item = self.model.rows[rows[0]] if len(rows) == 1 else None
        return item if item and item.state == "done" else None

    def compare_selected(self) -> None:
        if (item := self._finished_selection()) and not item.result.copied:
            CompareWindow(item.path, item.result, self).show()

    def reveal_selected(self) -> None:
        if item := self._finished_selection():
            if Path(item.result.output).exists():
                reveal(item.result.output)

    # ---- running

    def _eligible(self) -> list[int]:
        sig = self._signature()
        return [i for i, item in enumerate(self.model.rows) if item.attempted != sig]

    def toggle_run(self) -> None:
        if self.batch:
            self.batch.cancel()
            self.go.setEnabled(False)
            self.go.setText("Stopping…")
            return
        self._save()
        tasks = []
        for i in self._eligible():
            item = self.model.rows[i]
            earlier = Path(item.result.output) if item.result else None
            tasks.append(Task(i, item.path, destination(item.path, item.root, self.out_dir), earlier))
            item.state = "queued"
        if not tasks:
            return
        self.batch_total, self.batch_done = len(tasks), 0
        self.batch_signature = self._signature()
        self.batch = Batch(tasks, self.current_settings())
        self.timer.start()
        self.model.dataChanged.emit(self.model.index(0), self.model.index(len(self.model.rows) - 1))
        self._refresh()

    def _poll(self) -> None:
        if not self.batch:
            return
        messages = self.batch.poll()
        for kind, i, *data in messages:
            item = self.model.rows[i]
            if kind == "start":
                item.state = "working"
            else:
                self.batch_done += 1
                item.attempted = self.batch_signature
                if kind == "done":
                    item.state, item.result, item.error = "done", data[0], ""
                else:
                    item.state, item.error = "failed", data[0]
            self.model.touch(i)
        if self.batch.finished:
            self.batch = None
            self.timer.stop()
            for i, item in enumerate(self.model.rows):
                if item.state in ("queued", "working"):
                    item.state = "done" if item.result else "waiting"
                    self.model.touch(i)
            self._refresh()
        elif messages:
            self._refresh_total()

    def _refresh_total(self) -> None:
        rows = self.model.rows
        done = [i.result for i in rows if i.state == "done"]
        if self.batch:
            text = f"{self.batch_done:,} of {self.batch_total:,}"
        else:
            text = f"{len(rows):,} image" + ("s" if len(rows) != 1 else "")
        if done:
            saved = sum(r.original_size - r.new_size for r in done)
            text += f", {size_text(saved)} saved" if saved > 0 else ""
        else:
            text += f", {size_text(sum(i.size for i in rows))}"
        failed = sum(i.state == "failed" for i in rows)
        if failed:
            text += f", {failed:,} failed"
        self.total.setText(text)
        self.progress.set(self.batch_done / self.batch_total if self.batch else 0.0)

    def _refresh_actions(self, *_) -> None:
        item, busy = self._finished_selection(), self.batch is not None
        self.compare.setEnabled(bool(item) and not item.result.copied)
        self.show_file.setEnabled(bool(item))
        self.remove.setEnabled(not busy and bool(self.selected()))
        for w in (self.clear, self.add_files, self.add_folder):
            w.setEnabled(not busy)

    def _refresh(self, *_) -> None:
        self.stack.setCurrentIndex(1 if self.model.rows else 0)
        busy = self.batch is not None
        for w in (self.options, self.folder, self.same):
            w.setEnabled(not busy)
        n = len(self._eligible())
        self.go.setEnabled(busy or n > 0)
        self.go.setText("Stop" if busy else "Compress" if n < 2 else f"Compress {n:,} images")
        self._refresh_actions()
        self._refresh_total()

    # ---- window events

    def _dropped(self, e) -> list[Path]:
        return [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]

    def dragEnterEvent(self, e):
        if not self.batch and any(p.is_dir() or p.suffix.lower() in EXTENSIONS for p in self._dropped(e)):
            e.acceptProposedAction()
            set_property(self.drop, "active", True)

    def dragLeaveEvent(self, _):
        set_property(self.drop, "active", False)

    def dropEvent(self, e):
        set_property(self.drop, "active", False)
        e.acceptProposedAction()
        self.add_paths(self._dropped(e))

    def closeEvent(self, e):
        self._save()
        if self.batch:
            self.timer.stop()
            self.batch.stop_now()
            self.batch = None
        e.accept()


class App(QApplication):
    """Also accepts files dropped on the macOS Dock icon or sent by Open With."""

    window: Window | None = None

    def event(self, e):
        if e.type() == QEvent.Type.FileOpen and self.window:
            if not self.window.batch:
                self.window.add_paths([Path(e.file())])
            return True
        return super().event(e)


def prepare(app: QApplication) -> None:
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    if sys.platform == "win32":
        font = app.font()
        font.setFamilies(["Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI", "Malgun Gothic"])
        app.setFont(font)
    if sys.platform != "darwin":  # macOS uses the bundle's icon
        app.setWindowIcon(QIcon(str(HERE / "icon.png")))


def main() -> int:
    multiprocessing.freeze_support()
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ImageShrink")
    app = App(sys.argv)
    prepare(app)
    app.window = Window()
    app.window.show()
    app.window.add_paths(Path(a) for a in sys.argv[1:])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
