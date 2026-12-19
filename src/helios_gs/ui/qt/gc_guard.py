"""Run Python's cyclic garbage collector only on the Qt main thread.

Python normally collects reference cycles on whichever thread happens to be
allocating, often a plugin thread (radios, video, overlay). If that frees a
Qt wrapper, PySide queues the C++ delete for the main thread, and deleting
pyqtgraph's context menus that way can deadlock (seen with PySide6 6.12): the
window freezes for good. So while the window is up, automatic collection is
off and a main-thread timer collects instead:

* generation 0 every ``interval_ms`` (young objects: cheap),
* generation 1 every ``mid_every`` ticks,
* a full collection every ``full_every_s`` seconds.

Objects that exist after startup are frozen (``gc.freeze``) so full
collections don't rescan them. Plain objects without cycles are unaffected:
reference counting frees them immediately, on any thread, as before.
"""

from __future__ import annotations

import gc
import logging
import time

from PySide6.QtCore import QObject, QTimer

log = logging.getLogger(__name__)


class MainThreadGC(QObject):
    """Collect garbage from a QTimer on the thread that creates this object."""

    def __init__(self, interval_ms: int = 250, mid_every: int = 8, full_every_s: float = 60.0,
                 slow_ms: float = 100.0):
        super().__init__()
        self.mid_every = mid_every
        self.full_every_s = full_every_s
        self.slow_ms = slow_ms
        self.ticks = 0
        self.collections = {0: 0, 1: 0, 2: 0}
        self.last_full = time.monotonic()
        self.max_ms = 0.0
        self._was_enabled = gc.isenabled()
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.collect)

    def start(self, freeze: bool = True) -> None:
        gc.collect()
        if freeze:
            gc.freeze()  # startup objects (panels, plots, plugins) live for the whole session
        gc.disable()
        self.timer.start()

    def stop(self) -> None:
        self.timer.stop()
        if self._was_enabled:
            gc.enable()

    def collect(self) -> int:
        """One timer tick: the generation that is due. Returns the generation collected."""
        self.ticks += 1
        now = time.monotonic()
        if now - self.last_full >= self.full_every_s:
            gen, self.last_full = 2, now
        elif self.ticks % self.mid_every == 0:
            gen = 1
        else:
            gen = 0
        t = time.perf_counter()
        gc.collect(gen)
        ms = (time.perf_counter() - t) * 1000
        self.collections[gen] += 1
        self.max_ms = max(self.max_ms, ms)
        if ms > self.slow_ms:
            log.info("garbage collection (generation %d) took %.0f ms", gen, ms)
        return gen
