"""Garbage collection runs only on the Qt main thread while the window is up."""

import gc
import os
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class Cycle:
    freed_on: list[str] = []

    def __init__(self):
        self.me = self  # reference cycle: only the cyclic collector frees it

    def __del__(self):
        Cycle.freed_on.append(threading.current_thread().name)


def test_cycles_from_other_threads_are_freed_on_the_main_thread(qtbot):
    pytest.importorskip("PySide6")
    from helios_gs.ui.qt.gc_guard import MainThreadGC

    was = gc.isenabled()
    c = MainThreadGC(interval_ms=20, mid_every=2, full_every_s=0.2)
    c.start(freeze=False)
    try:
        assert not gc.isenabled()

        def worker():
            for _ in range(5000):  # far past the automatic gen-0 threshold
                Cycle()

        Cycle.freed_on.clear()
        t = threading.Thread(target=worker, name="plugin-thread")
        t.start()
        t.join()
        assert Cycle.freed_on == []  # nothing collected on the plugin thread
        qtbot.waitUntil(lambda: len(Cycle.freed_on) == 5000, timeout=3000)
        assert set(Cycle.freed_on) == {threading.main_thread().name}
        qtbot.waitUntil(lambda: c.collections[2] > 0 and c.collections[1] > 0, timeout=3000)
        assert c.collect() in (0, 1, 2)
    finally:
        c.stop()
    assert gc.isenabled() == was
