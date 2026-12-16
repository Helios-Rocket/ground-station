"""Qt UI smoke test against a fully simulated station (runs offscreen)."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from helios_gs.core.config import load_config  # noqa: E402
from helios_gs.ui.api import StationAPI  # noqa: E402


@pytest.fixture
def window(qtbot, make_station, tmp_path):
    from helios_gs.ui.qt.main_window import MainWindow

    cfg = load_config("config/sim.yaml")
    plugins = [p.model_dump() for p in cfg.plugins if p.type != "obs"]
    for p in plugins:
        if p["type"] == "overlay":
            p["port"] = 0  # don't collide with a running instance; bind any free port
    gs = make_station(plugins, location=cfg.station.location.model_dump())
    gs.start()
    win = MainWindow(StationAPI(gs))
    qtbot.addWidget(win)
    win.show()
    yield win, gs


def pump(qtbot, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qtbot.wait(50)


def test_all_panels_render_live_data(qtbot, window):
    win, gs = window
    for i in range(win.tabs.count()):  # visit each tab so every panel renders
        win.tabs.setCurrentIndex(i)
        pump(qtbot, 0.6)
    tel = win.panels[0]
    assert "position.fw_nose" in tel.items and "telemetry.telemega" in tel.items
    assert tel.series  # plots have data
    trk = win.panels[1]
    assert set(trk.widgets) == {"tracker_a", "tracker_b"}
    radios = win.panels[2]
    assert "selected radio" in radios.widgets["winter_div"].head.text()
    health = win.health
    assert health.table.rowCount() == len(gs.plugins)
    debug = win.panels[-1]
    assert "fw_nose" in debug.text.toPlainText()
    assert win.tick_cost_ms < 200, win.tick_cost_ms
    win.tabs.setCurrentIndex(0)
    pump(qtbot, 0.5)
    out = os.environ.get("HELIOS_SCREENSHOT")
    if out:
        win.grab().save(out)


def test_tracker_buttons_send_commands(qtbot, window):
    win, gs = window
    w = win.panels[1].widgets["tracker_b"]
    from PySide6.QtWidgets import QPushButton

    enable = next(b for b in w.findChildren(QPushButton) if b.text() == "Enable")
    enable.click()
    w.az_in.setValue(123.0)
    w.el_in.setValue(33.0)
    point = next(b for b in w.findChildren(QPushButton) if b.text() == "Point")
    point.click()
    p = gs.plugin("tracker_b")
    qtbot.waitUntil(lambda: p.state["target"] == [123.0, 33.0], timeout=3000)
    w.mode.click()  # -> auto
    qtbot.waitUntil(lambda: p.state["mode"] == "auto", timeout=3000)


def test_debug_raw_send(qtbot, window):
    win, gs = window
    debug = win.panels[-1]
    debug.target.setCurrentText("fw_nose")
    debug.cmd.setText("?DT4")
    debug.eol.setCurrentText("\\r\\n")
    debug._send()
    p = gs.plugin("fw_nose")
    qtbot.waitUntil(lambda: b"?DT4\r\n" in bytes(p._ser.written), timeout=3000)
