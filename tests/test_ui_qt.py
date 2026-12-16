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
    assert "position.sustainer_fw" in tel.items and "telemetry.booster_telemega" in tel.items
    assert tel.series  # plots have data
    trk = win.panels[1]
    assert set(trk.widgets) == {"tracker_sustainer", "tracker_booster"}
    assert "tracks SUSTAINER" in trk.widgets["tracker_sustainer"].title()
    assert "tracks BOOSTER" in trk.widgets["tracker_booster"].title()
    assert any("SUSTAINER" in i.text(0) for i in tel.items.values())
    radios = win.panels[2]
    assert "selected radio" in radios.widgets["sustainer_winter_div"].head.text()
    health = win.health
    assert health.table.rowCount() == len(gs.plugins)
    debug = win.panels[-1]
    assert "sustainer_fw" in debug.text.toPlainText()
    assert win.tick_cost_ms < 200, win.tick_cost_ms
    win.tabs.setCurrentIndex(0)
    pump(qtbot, 0.5)
    out = os.environ.get("HELIOS_SCREENSHOT")
    if out:
        win.grab().save(out)


def test_tracker_buttons_send_commands(qtbot, window):
    win, gs = window
    w = win.panels[1].widgets["tracker_booster"]
    from PySide6.QtWidgets import QPushButton

    enable = next(b for b in w.findChildren(QPushButton) if b.text() == "Enable")
    enable.click()
    w.az_in.setValue(123.0)
    w.el_in.setValue(33.0)
    point = next(b for b in w.findChildren(QPushButton) if b.text() == "Point")
    point.click()
    p = gs.plugin("tracker_booster")
    qtbot.waitUntil(lambda: p.state["target"] == [123.0, 33.0], timeout=3000)
    # Manual point overrides auto; the button must reflect that before we re-enable auto.
    qtbot.waitUntil(lambda: p.state["mode"] == "manual" and not w.mode.isChecked(), timeout=3000)
    w.mode.click()  # -> auto
    qtbot.waitUntil(lambda: p.state["mode"] == "auto", timeout=3000)


def test_debug_raw_send(qtbot, window):
    win, gs = window
    debug = win.panels[-1]
    debug.target.setCurrentText("sustainer_fw")
    debug.cmd.setText("?DT4")
    debug.eol.setCurrentText("\\r\\n")
    debug._send()
    p = gs.plugin("sustainer_fw")
    qtbot.waitUntil(lambda: b"?DT4\r\n" in bytes(p._ser.written), timeout=3000)


def test_debug_autoscroll_toggle(qtbot, window):
    win, _gs = window
    debug = win.panels[-1]
    win.tabs.setCurrentWidget(debug)
    sb = debug.text.verticalScrollBar()
    for i in range(300):  # enough lines to scroll
        debug._append(f"line {i}")
    assert sb.value() == sb.maximum() > 0  # following the tail

    debug.autoscroll.click()
    assert debug.autoscroll.text() == "Auto-scroll: OFF"
    sb.setValue(10)  # user scrolls up to read
    for i in range(100):
        debug._append(f"more {i}")
    pump(qtbot, 0.5)  # live data keeps arriving too
    assert sb.value() == 10  # view did not jump

    debug.autoscroll.click()
    assert debug.autoscroll.text() == "Auto-scroll: ON"
    assert sb.value() == sb.maximum()


def test_debug_autoscroll_off_keeps_place_when_buffer_trims(qtbot, window):
    win, _gs = window
    debug = win.panels[-1]
    win.tabs.setCurrentWidget(debug)
    debug.pause.setChecked(True)  # isolate from live data
    debug.text.clear()
    debug.text.setMaximumBlockCount(200)
    for i in range(200):
        debug._append(f"line {i}")
    debug.autoscroll.click()
    sb = debug.text.verticalScrollBar()
    sb.setValue(100)
    first_visible = debug.text.cursorForPosition(debug.text.rect().topLeft()).block().text()
    debug._append("\n".join(f"new {i}" for i in range(20)))  # trims 20 from the top
    assert debug.text.cursorForPosition(debug.text.rect().topLeft()).block().text() == first_visible
