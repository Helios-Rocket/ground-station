"""Shared fixtures: build a GroundStation from an inline config in a temp dir."""

import gc
import os
import tempfile
import time

# Never speak through the real OS voice during tests (engine: command still runs).
os.environ.setdefault("HELIOS_SILENT", "1")
# Saved stream presets go to a throwaway file, never the developer's own.
os.environ["HELIOS_PRESETS_FILE"] = os.path.join(tempfile.mkdtemp(prefix="helios-presets-"), "presets.json")

import pytest

from helios_gs.core.app import GroundStation
from helios_gs.core.config import AppConfig
from helios_gs.sim.flight import FlightProfile, reset_shared_profile


@pytest.fixture
def make_station(tmp_path):
    stations = []

    def _make(plugins, sim=None, **station):
        cfg = AppConfig.model_validate(
            {"station": {"recording_dir": str(tmp_path), "status_period": 0.2, **station},
             "plugins": plugins, "sim": sim or {}})
        gs = GroundStation(cfg, session_name="test")
        stations.append(gs)
        return gs

    yield _make
    for gs in stations:
        if gs.started:
            gs.stop()


@pytest.fixture(autouse=True)
def fast_flight():
    """Short flight profile that is already in boost when tests start."""
    reset_shared_profile(FlightProfile(pad_s=0.0, landed_s=1.0, start=time.monotonic() - 1.0))
    yield
    reset_shared_profile(None)


@pytest.fixture(autouse=True)
def collect_garbage_on_main_thread():
    """Free each test's Qt objects here, on the main thread.

    Otherwise a later garbage collection can run on a plugin thread; PySide then
    hands the C++ delete to the main thread, and deleting pyqtgraph's context
    menus that way can deadlock (seen with PySide6 6.12) and hang the suite.
    """
    yield
    gc.collect()


def wait_for(pred, timeout=5.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(interval)
    return False


def make_mbtiles(path, color="#ff0000", zooms=range(8, 13), radius=1, center=(-117.807167, 35.353333)):
    """Tiny offline map: solid-colour PNG tiles in a (2r+1)^2 block around ``center``."""
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    from helios_gs.maps.tiles import TileStore, lonlat_to_tile

    img = QImage(256, 256, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    png = bytes(buf.data())
    store = TileStore(path, create=True)
    rows = []
    for z in zooms:
        tx, ty = lonlat_to_tile(*center, z)
        rows += [(z, tx + dx, ty + dy, png) for dx in range(-radius, radius + 1)
                 for dy in range(-radius, radius + 1)]
    store.put_many(rows)
    store.set_metadata(name="test", format="png", attribution="test tiles")
    store.close()
    return path
