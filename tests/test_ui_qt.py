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
    from helios_gs.sim.devices import set_rate_override

    set_rate_override(cfg.sim.rate_hz)  # same data rates as `helios-gs config/sim.yaml`
    gs.start()
    win = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win)
    win.show()
    yield win, gs


def temp_settings(tmp_path):
    """Per-test layout storage, so tests never touch the user's saved layout."""
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)


def pump(qtbot, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qtbot.wait(50)


def test_all_panels_render_live_data(qtbot, window):
    win, gs = window
    for p in win.panels:  # bring each panel to the front so every one renders
        win.show_panel(p)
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
    win.show_panel(win.panels[0])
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
    win.show_panel(debug)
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
    win.show_panel(debug)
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


def test_ring_series_wraps_and_stays_contiguous():
    from helios_gs.ui.qt.panels import RingSeries

    r = RingSeries(100)
    for i in range(1000):
        r.append(i, i * 2)
        x, y = r.view()
        assert len(x) == min(i + 1, 100) and x[-1] == i and y[-1] == 2 * i
    x, y = r.view()
    assert list(x) == list(range(900, 1000)) and x.flags["C_CONTIGUOUS"]


def test_plots_fast_at_100hz_sim(qtbot, tmp_path):
    """Whole simulated station at 100 Hz: plots redraw at ~30 Hz, UI tick stays cheap."""
    from helios_gs.core.app import GroundStation
    from helios_gs.ui.qt.main_window import MainWindow

    cfg = load_config("config/sim.yaml")
    assert cfg.sim.rate_hz == 100 and cfg.ui_settings.plot_hz == 30
    cfg.station.recording_dir = tmp_path
    cfg.plugins = [p for p in cfg.plugins if p.type not in ("obs", "overlay")]
    gs = GroundStation(cfg, session_name="t")
    gs.start()
    try:
        win = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
        qtbot.addWidget(win)
        win.show()
        tel = win.panels[0]
        win.show_panel(tel)
        calls = []
        curve = None

        def count_redraws():
            nonlocal curve
            key = ("booster_telemega", "AGL")
            if curve is None and key in tel.curves:
                curve = tel.curves[key]
                orig = curve.setData

                def wrapped(*a, **k):
                    calls.append(1)
                    return orig(*a, **k)

                curve.setData = wrapped

        costs = []
        end = time.monotonic() + 3
        while time.monotonic() < end:
            qtbot.wait(20)
            count_redraws()
            costs.append(win.tick_cost_ms)
        packets = gs.plugin("booster_telemega").status.counters.get("packets", 0)
        assert packets > 200, packets  # ~100 Hz for ~3 s
        assert len(calls) > 30, len(calls)  # well above the old 5 Hz
        costs.sort()
        print(f"UI tick median {costs[len(costs) // 2]:.1f} ms, p95 {costs[int(len(costs) * .95)]:.1f} ms")
        assert costs[len(costs) // 2] < 25
    finally:
        gs.stop()


def test_panels_are_docks_that_float_and_rearrange(qtbot, window):
    from PySide6.QtCore import Qt

    win, _gs = window
    assert len(win.docks) == len(win.panels)
    tel_dock = win.docks[type(win.panels[0])]
    dbg = win.panels[-1]
    dbg_dock = win.docks[type(dbg)]

    # Dashboard preset: several panels visible at the same time.
    win.layout_dashboard()
    pump(qtbot, 0.3)
    visible = [p.title for p in win.panels if win.panel_visible(p)]
    assert len(visible) >= 4, visible
    # ...and the stacked ones really are tabs (not silently left floating/hidden).
    assert win.tabifiedDockWidgets(win.docks[type(win.health)])

    # Pop the debug console out into its own window: it keeps rendering.
    dbg_dock.setFloating(True)
    pump(qtbot, 0.5)
    assert dbg_dock.isFloating() and win.panel_visible(dbg)
    n = dbg.text.blockCount()
    pump(qtbot, 0.5)
    assert dbg.text.blockCount() > n  # live data still arriving in the floating window

    # Move it next to telemetry, then stack it as a tab on telemetry.
    dbg_dock.setFloating(False)
    win.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dbg_dock)
    win.tabifyDockWidget(tel_dock, dbg_dock)
    assert dbg_dock in win.tabifiedDockWidgets(tel_dock)

    # Tabs preset: one panel at a time (all others are background tabs).
    win.layout_tabs()
    win.show_panel(win.panels[0])
    pump(qtbot, 0.3)
    assert [win.panel_visible(p) for p in win.panels].count(True) == 1
    assert len(win.tabifiedDockWidgets(tel_dock)) == len(win.panels) - 1


def test_closed_panel_still_drains_and_can_be_reopened(qtbot, window):
    win, _gs = window
    dbg = win.panels[-1]
    dock = win.docks[type(dbg)]
    dock.close()
    pump(qtbot, 0.5)
    assert not dbg.isVisible() and len(dbg.sub) < 1000  # subscription not backing up
    dock.toggleViewAction().trigger()  # View menu entry
    pump(qtbot, 0.2)
    assert dock.isVisible()
    win.dock_all()
    win.show_all()
    assert all(d.isVisible() for d in win.docks.values())


def test_layout_saved_and_restored(qtbot, window, tmp_path):
    from helios_gs.ui.qt.main_window import MainWindow

    win, gs = window
    vid = next(p for p in win.panels if p.title == "Video")
    win.docks[type(vid)].close()
    dbg_dock = win.docks[type(win.panels[-1])]
    dbg_dock.setFloating(True)
    pump(qtbot, 0.2)
    win.close()  # saves layout

    win2 = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win2)
    win2.show()
    pump(qtbot, 0.3)
    assert not win2.docks[type(vid)].isVisible()
    assert win2.docks[type(win2.panels[-1])].isFloating()

    # A layout saved by an incompatible version is ignored, not half-applied.
    s = temp_settings(tmp_path)
    s.setValue("window/state", b"garbage")
    win3 = MainWindow(StationAPI(gs), settings=s)
    qtbot.addWidget(win3)
    assert win3.restore_layout() is False
