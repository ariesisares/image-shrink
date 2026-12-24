"""Runs a batch in a child process, several images at a time.

A separate process keeps the window responsive and means one malformed image
can't take the app down: if the child dies, the batch carries on without it.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .engine import Settings

_ctx = mp.get_context("spawn")
GRACE_SECONDS = 5
WORKERS = max(2, min(8, (os.cpu_count() or 4) - 1))
PIXEL_BUDGET = 150_000_000  # decoded at once; keeps memory in check


@dataclass(frozen=True)
class Task:
    id: int
    source: Path
    folder: Path
    replace: Path | None = None


class _Budget:
    """Lets many small images run together, but few huge ones."""

    def __init__(self, limit: int):
        self.limit, self.used, self.cond = limit, 0, threading.Condition()

    def take(self, n: int) -> None:
        with self.cond:
            self.cond.wait_for(lambda: self.used == 0 or self.used + n <= self.limit)
            self.used += n

    def give(self, n: int) -> None:
        with self.cond:
            self.used -= n
            self.cond.notify_all()


def _run(conn, cancel, tasks: list[Task], settings: Settings, workers: int) -> None:
    from PIL import Image

    from .engine import ImageError, compress

    budget, lock = _Budget(PIXEL_BUDGET), threading.Lock()

    def send(*message) -> None:
        with lock:
            conn.send(message)

    def work(task: Task) -> None:
        if cancel.is_set():
            return
        try:
            with Image.open(task.source) as im:
                pixels = im.width * im.height
        except Exception:
            pixels = 1  # compress() reports the actual problem
        budget.take(pixels)
        try:
            if cancel.is_set():
                return
            send("start", task.id)
            send("done", task.id, compress(task.source, task.folder, settings, task.replace))
        except ImageError as e:
            send("error", task.id, str(e))
        except Exception as e:
            send("error", task.id, f"Unexpected problem: {type(e).__name__}: {e}")
        finally:
            budget.give(pixels)

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(work, tasks))
    send("finished")
    conn.close()


class Batch:
    """A running batch. Call `poll` regularly from the UI thread."""

    def __init__(self, tasks: list[Task], settings: Settings, workers: int = WORKERS):
        self._settings, self._workers = settings, workers
        self._left = {t.id: t for t in tasks}
        self._started: set[int] = set()
        self._suspects: list[Task] = []
        self._new_folders = {t.folder for t in tasks if not t.folder.exists()}
        self._deadline: float | None = None
        self.finished = False
        self._spawn()

    def _spawn(self) -> None:
        # After a crash, retry what was running one by one to find the culprit.
        tasks = self._suspects or list(self._left.values())
        workers = 1 if self._suspects else self._workers
        self._started = set()
        self._conn, child = _ctx.Pipe(duplex=False)
        self._cancel = _ctx.Event()
        self._proc = _ctx.Process(
            target=_run, args=(child, self._cancel, tasks, self._settings, workers), daemon=True)
        self._proc.start()
        child.close()

    def cancel(self) -> None:
        if self._deadline is None:
            self._cancel.set()
            self._deadline = time.monotonic() + GRACE_SECONDS

    def poll(self) -> list[tuple]:
        """New ("start" | "done" | "error", id, ...) messages; sets `finished`."""
        messages: list[tuple] = []
        if self.finished:
            return messages
        over = crashed = False
        try:
            while not over and self._conn.poll():
                m = self._conn.recv()
                if m[0] == "finished":
                    over = True
                    continue
                if m[0] == "start":
                    self._started.add(m[1])
                else:
                    self._started.discard(m[1])
                    self._left.pop(m[1], None)
                messages.append(m)
        except (EOFError, OSError):
            crashed = True
        if self._deadline and time.monotonic() > self._deadline and self._proc.is_alive():
            self._proc.kill()
        if crashed:
            self._tidy()
            running = [self._left[i] for i in self._started]
            if self._deadline:
                over = True
            elif self._suspects or len(running) <= 1:
                blame = running or list(self._left.values())[:1]
                for t in blame:
                    self._left.pop(t.id, None)
                    messages.append(("error", t.id, "This image made the compressor stop, so it was skipped"))
                over = True
            else:
                self._suspects = running
                self._spawn()
                return messages
        if over:
            self._proc.join(2)
            self._suspects = [t for t in self._suspects if t.id in self._left]
            if self._left and not self._deadline:
                self._spawn()
            else:
                self.finished = True
                self._remove_empty_folders()
        return messages

    def stop_now(self) -> None:
        self.cancel()
        self._proc.join(GRACE_SECONDS)
        if self._proc.is_alive():
            self._proc.kill()
            self._proc.join(2)
        self._tidy()
        self._remove_empty_folders()
        self.finished = True

    def _tidy(self) -> None:
        """Clear half-written files left by a killed process."""
        self._proc.join(2)
        for folder in {t.folder for t in self._left.values()}:
            for tmp in folder.glob(f".imgshrink-{self._proc.pid}-*"):
                tmp.unlink(missing_ok=True)
        for t in (self._left[i] for i in self._started if i in self._left):
            for f in t.folder.iterdir() if t.folder.exists() else ():
                if f.stem.startswith(t.source.stem) and f.is_file() and f.stat().st_size == 0:
                    f.unlink(missing_ok=True)

    def _remove_empty_folders(self) -> None:
        for folder in sorted(self._new_folders, key=lambda f: -len(f.parts)):
            try:
                folder.rmdir()
            except OSError:
                pass  # has files in it, or was never created
