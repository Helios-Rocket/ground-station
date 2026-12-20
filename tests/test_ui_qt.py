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
    maps = tmp_path / "maps"
    maps.mkdir()
    from tests.conftest import make_mbtiles

    make_mbtiles(maps / "test-usgs_imagery.mbtiles", "#c04040")
    gs.config.ui_settings.maps_dir = maps  # hermetic: never the real maps/ folder
    gs.start()
    win = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win)
    win.show()
    yield win, gs


def temp_settings(tmp_path):
    """Per-test layout storage, so tests never touch the user's saved layout."""
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)


def panel(win, title):
    """Look a panel up by title, so tests don't depend on panel order."""
    return next(p for p in win.panels if p.title == title)


def pump(qtbot, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qtbot.wait(50)


def test_all_panels_render_live_data(qtbot, window):
    win, gs = window
    for p in win.panels:  # bring each panel to the front so every one renders
        win.show_panel(p)
        pump(qtbot, 0.6)
    tel = panel(win, "Telemetry")
    assert "position.sustainer_fw" in tel.items and "telemetry.booster_telemega" in tel.items
    assert tel.series  # plots have data
    trk = panel(win, "Trackers")
    assert set(trk.widgets) == {"tracker_sustainer", "tracker_booster"}
    assert "tracks SUSTAINER" in trk.widgets["tracker_sustainer"].title()
    assert "tracks BOOSTER" in trk.widgets["tracker_booster"].title()
    assert any("SUSTAINER" in i.text(0) for i in tel.items.values())
    radios = panel(win, "Radios")
    assert "RSSI" in radios.widgets["sustainer_winter"].head.text()
    assert "SF7" in radios.widgets["sustainer_winter"].cfg.text()
    health = win.health
    assert health.table.rowCount() == len(gs.plugins)
    debug = panel(win, "Debug")
    assert "sustainer_fw" in debug.text.toPlainText()
    assert win.tick_cost_ms < 200, win.tick_cost_ms
    win.show_panel(panel(win, "Telemetry"))
    pump(qtbot, 0.5)
    out = os.environ.get("HELIOS_SCREENSHOT")
    if out:
        win.grab().save(out)


def test_tracker_buttons_send_commands(qtbot, window):
    win, gs = window
    w = panel(win, "Trackers").widgets["tracker_booster"]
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


def test_tracker_sliders_move_from_the_trackers_zero(qtbot, window):
    win, gs = window
    w = panel(win, "Trackers").widgets["tracker_booster"]
    p = gs.plugin("tracker_booster")
    gs.send_command("tracker_booster", "enable")
    qtbot.waitUntil(lambda: p.state["device_state"] not in ("disabled", "unknown"), timeout=3000)
    gs.send_command("tracker_booster", "set_invert", az=False, el=False)  # whatever sim.yaml says
    qtbot.waitUntil(lambda: not any(p.state["invert"].values()), timeout=3000)
    az, el = w.sliders
    assert (az.minimum(), az.maximum()) == (-1800, 1800)  # from the tracker's zero: no seam
    for v in range(0, -500, -50):  # a drag: many changes, few commands
        az.setValue(v)
    el.setValue(1200)
    qtbot.waitUntil(lambda: b"AXES -45.00 120.00" in bytes(p._ser.written), timeout=3000)
    assert bytes(p._ser.written).count(b"AXES") <= 3 and p.state["mode"] == "manual"
    w.invert["el"].setChecked(True)  # polarity: the el servo turns the other way
    qtbot.waitUntil(lambda: p.state["invert"]["el"], timeout=3000)
    qtbot.waitUntil(lambda: b"AXES -45.00 -120.00" in bytes(p._ser.written), timeout=3000)
    # The offset pad: dragging it sets this tracker's nudge (and only this one's).
    for v in range(1, 11):
        w.nudge.set_offset(v * 0.5, -v * 0.25)
    qtbot.waitUntil(lambda: p.state["nudge"] == [5.0, -2.5], timeout=3000)
    assert gs.plugin("tracker_sustainer").state["nudge"] == [0.0, 0.0]
    w.nudge.mouseDoubleClickEvent(None)  # back to centre
    qtbot.waitUntil(lambda: p.state["nudge"] == [0.0, 0.0], timeout=3000)


def test_tracker_widget_size_does_not_follow_its_values(qtbot):
    """Changing numbers and long status text must not resize the panel (it reflowed the rest)."""
    from helios_gs.ui.qt.panels import TrackerWidget

    class Api:
        def vehicle(self, name):
            return "booster"

        def send(self, *a, **kw):
            pass

    w = TrackerWidget(Api(), "trk")
    qtbot.addWidget(w)
    w.show()
    base = {"mode": "manual", "location": None, "connected": True, "target": None}
    w.update_state({**base, "az": 1.0, "el": 1.0, "device_state": "idle"})
    size = w.sizeHint().toTuple()
    w.update_state({**base, "az": 359.99, "el": -88.5, "device_state": "moving",
                    "device_id": {"name": "a-very-long-tracker-name", "firmware": "1.0.0"},
                    "target": [359.999, 89.999], "device_target": [359.99, 89.99],
                    "last_error": "x" * 200, "last_ack": "ENABLE"})
    w.update_solution({"az": 359.99, "el": 89.99, "range_m": 123456.0}, "position.some_long_source")
    w.sliders[1].setValue(-1800)
    assert w.sizeHint().toTuple() == size  # neither wider nor taller
    assert not w.info.wordWrap()  # a wrapped label under-reports its height: it got cut off


def test_debug_raw_send(qtbot, window):
    win, gs = window
    debug = panel(win, "Debug")
    debug.target.setCurrentText("sustainer_fw")
    debug.cmd.setText("?DT4")
    debug.eol.setCurrentText("\\r\\n")
    debug._send()
    p = gs.plugin("sustainer_fw")
    qtbot.waitUntil(lambda: b"?DT4\r\n" in bytes(p._ser.written), timeout=3000)


def test_debug_autoscroll_toggle(qtbot, window):
    win, _gs = window
    debug = panel(win, "Debug")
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
    debug = panel(win, "Debug")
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
        tel = panel(win, "Telemetry")
        win.show_panel(tel)
        calls = []
        curve = None

        def count_redraws():
            nonlocal curve
            key = (0, "telemetry.booster_telemega", "height_m")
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
    tel_dock = win.docks[type(panel(win, "Telemetry"))]
    dbg = panel(win, "Debug")
    dbg_dock = win.docks[type(dbg)]

    # Dashboard preset: several panels visible at the same time.
    win.layout_dashboard()
    pump(qtbot, 0.3)
    visible = [p.title for p in win.panels if win.panel_visible(p)]
    assert len(visible) >= 3, visible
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
    win.show_panel(panel(win, "Telemetry"))
    pump(qtbot, 0.3)
    assert [win.panel_visible(p) for p in win.panels].count(True) == 1
    assert len(win.tabifiedDockWidgets(tel_dock)) == len(win.panels) - 1


def test_closed_panel_still_drains_and_can_be_reopened(qtbot, window):
    win, _gs = window
    dbg = panel(win, "Debug")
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
    dbg_dock = win.docks[type(panel(win, "Debug"))]
    dbg_dock.setFloating(True)
    pump(qtbot, 0.2)
    win.close()  # saves layout

    win2 = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win2)
    win2.show()
    pump(qtbot, 0.3)
    assert not win2.docks[type(vid)].isVisible()
    assert win2.docks[type(panel(win2, "Debug"))].isFloating()

    # A layout saved by an incompatible version is ignored, not half-applied.
    s = temp_settings(tmp_path)
    s.setValue("window/state", b"garbage")
    win3 = MainWindow(StationAPI(gs), settings=s)
    qtbot.addWidget(win3)
    assert win3.restore_layout() is False


def test_default_layout_matches_dashboard(qtbot, window):
    """Trackers+Health | Video+Radios+Stream on top, Telemetry+Debug below."""
    win, _gs = window
    pump(qtbot, 0.3)
    by_title = {p.title: p for p in win.panels}
    d = {t: win.docks[type(p)] for t, p in by_title.items()}
    assert d["Health / Preflight"] in win.tabifiedDockWidgets(d["Trackers"])
    assert {d["Radios"], d["Stream"]} <= set(win.tabifiedDockWidgets(d["Video"]))
    assert d["Debug"] in win.tabifiedDockWidgets(d["Telemetry"])
    for t in ("Trackers", "Video", "Telemetry"):
        assert win.panel_visible(by_title[t]), t
    trk, vid, tel = (d[t].geometry() for t in ("Trackers", "Video", "Telemetry"))
    assert trk.right() < vid.left()  # side by side
    assert trk.bottom() < tel.top() and tel.height() > 300  # plots below (trackers get the room)


def test_plot_reset_window_and_field_choice(qtbot, window):
    win, _gs = window
    tel = panel(win, "Telemetry")
    win.show_panel(tel)
    pump(qtbot, 1.0)
    alt = tel.series[("telemetry.booster_telemega", "height_m")]
    assert len(alt) > 10
    assert ("position.sustainer_fw.gs", "alt_m") not in tel.series  # station GPS not plotted

    # Reset: history gone, time axis restarts at ~0.
    tel.reset_plots()
    assert len(alt) == 0
    pump(qtbot, 0.5)
    x, _y = alt.view()
    assert len(x) > 0 and 0 <= x[0] < 1.0

    # Show only the last 10 s: x range follows "now".
    tel.set_window(10)
    pump(qtbot, 0.3)
    (x0, x1), _ = tel.plot_items[0].viewRange()
    assert x1 - x0 == pytest.approx(10, abs=0.5)
    tel.set_window(0)

    # Widening the window looks further back; it never shows time after "now".
    # Fake 5 minutes of history, then go 10 s -> 2 min.
    alt.clear()
    tel.t0 = time.time() - 300
    for i in range(2990):
        alt.append(i / 10, float(i))
    for secs in (10, 120):
        tel.set_window(secs)
        pump(qtbot, 0.2)
        now = time.time() - tel.t0
        (x0, x1), _ = tel.plot_items[0].viewRange()
        assert x1 == pytest.approx(now, abs=0.5) and x0 == pytest.approx(now - secs, abs=0.5)
        curve = tel.curves[(0, "telemetry.booster_telemega", "height_m")]
        xs, _ys = curve.getData()  # what is actually drawn (after clip-to-view)
        assert xs.min() <= now - secs + 1  # history fills the window back to its start
    # Short history + long window: still ends at now (left side empty).
    tel.reset_plots()
    tel.set_window(120)
    pump(qtbot, 0.3)
    (x0, x1), _ = tel.plot_items[0].viewRange()
    assert x1 == pytest.approx(time.time() - tel.t0, abs=0.5) and x0 < 0
    tel.set_window(0)

    # Choose fields: add a non-default field, remove a default one.
    key = "telemetry.booster_telemega"
    assert "v_batt" in tel.numeric[key]
    tel.set_graph_field(1, key, "v_batt", True)
    tel.set_graph_field(0, key, "height_m", False)
    assert (1, key, "v_batt") in tel.curves and (0, key, "height_m") not in tel.curves
    pump(qtbot, 0.3)
    assert len(tel.series[(key, "v_batt")]) > 0
    tel.add_graph("Battery", [(key, "v_pyro")])
    assert len(tel.plot_items) == 3 and (2, key, "v_pyro") in tel.curves
    tel._fill_graph_menu()  # menus build without error
    assert [a.text() for a in tel.graph_menu.actions()][:3] == [g.title for g in tel.graphs]
    tel.remove_graph(2)
    assert len(tel.plot_items) == 2


def test_graph_choices_persist(qtbot, window, tmp_path):
    from helios_gs.ui.qt.main_window import MainWindow

    win, gs = window
    tel = panel(win, "Telemetry")
    tel.add_graph("Battery", [("telemetry.booster_telemega", "v_batt")])
    tel.set_graph_field(0, "telemetry.booster_telemega", "height_m", False)
    tel.set_window(60)
    win.close()

    win2 = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win2)
    tel2 = panel(win2, "Telemetry")
    assert [g.title for g in tel2.graphs] == ["Altitude (m)", "Vertical speed (m/s)", "Battery"]
    assert not tel2.graphs[0].matches("telemetry.booster_telemega", "height_m")
    assert tel2.graphs[0].matches("telemetry.sustainer_telemini", "height_m")
    assert tel2.window_s == 60 and tel2.window_box.currentText() == "1 min"


def test_graph_spec_matching():
    from helios_gs.ui.qt.panels import GraphSpec

    g = GraphSpec("x", ["position.*:alt_m"])
    assert g.matches("position.a", "alt_m") and not g.matches("position.a.gs", "alt_m")
    assert not g.matches("telemetry.a", "alt_m")
    g.set("position.a", "alt_m", False)
    assert not g.matches("position.a", "alt_m") and g.matches("position.b", "alt_m")
    g.set("position.a", "alt_m", True)
    assert g.matches("position.a", "alt_m") and g.exclude == []
    g.set("position.a.gs", "alt_m", True)  # explicit opt-in to station GPS
    assert g.matches("position.a.gs", "alt_m")
    g.set("position.a.gs", "alt_m", False)
    assert g.include == ["position.*:alt_m"]


# ------------------------------------------------------------ options & setups
def _odd_value(o):
    """A valid non-default value for any option kind."""
    if o.kind == "bool":
        return not o.default
    if o.kind in ("int", "float"):
        v = o.default + 1 if o.maximum is None or o.default + 1 <= o.maximum else o.default - 1
        return type(o.default)(v)
    if o.kind == "choice":
        return next(c for c in o.options() if c != o.default)
    if o.kind == "set":
        return o.options()[:1]
    return o.default + "x"


def test_every_panel_has_options_that_apply(qtbot, window):
    win, _gs = window
    for p in win.panels:
        opts = p.options()
        assert opts, f"{p.title} has no options"
        for o in opts:  # each option on its own, then all together
            p.set_options({o.key: _odd_value(o)})
            assert p.opts[o.key] == o.coerce(_odd_value(o)), (p.title, o.key)
            p.tick(True)
        p.set_options(p.default_options())
        assert p.opts == p.default_options()
        dlg = win.open_options(p)
        assert dlg.values() == p.opts  # dialog shows current values faithfully
        dlg.reject()
    pump(qtbot, 0.3)


def test_options_dialog_edits_and_restores_defaults(qtbot, window):
    from PySide6.QtCore import Qt

    win, _gs = window
    video = next(p for p in win.panels if p.title == "Video")
    dlg = win.open_options(video)
    dlg.editors["columns"].setValue(1)
    lst = dlg.editors["hidden"]
    lst.item(0).setCheckState(Qt.CheckState.Checked)
    dlg.apply()
    hidden = lst.item(0).text()
    assert video.opts["columns"] == 1 and video.opts["hidden"] == [hidden]
    assert not video.boxes[hidden].isVisibleTo(video)
    dlg.set_values(video.default_options())  # what "Restore defaults" does
    dlg.accept()
    assert video.opts == video.default_options()
    assert all(b.isVisibleTo(video) for b in video.boxes.values())


def test_panel_option_behaviour(qtbot, window):
    win, _gs = window
    by = {p.title: p for p in win.panels}
    for t in ("Health / Preflight", "Debug"):
        win.show_panel(by[t])
    health, debug, trk = by["Health / Preflight"], by["Debug"], by["Trackers"]
    health.set_options({"hide_ok": True, "hidden_columns": ["Counters"], "sort": "name"})
    debug.set_options({"timestamps": False, "max_lines": 300})
    trk.set_options({"hidden": ["tracker_booster"], "show_controls": False})
    debug.text.clear()
    pump(qtbot, 1.0)
    states = [health.table.item(r, health.STATE_COL).text() for r in range(health.table.rowCount())]
    assert "OK" not in states and health.table.rowCount() < len(win.api.snapshot())
    assert health.table.isColumnHidden(health.COLS.index("Counters"))
    first = debug.text.document().firstBlock().text()
    assert first and not first[:2].isdigit()  # no HH:MM:SS prefix
    assert debug.text.maximumBlockCount() == 300
    assert not trk.widgets["tracker_booster"].isVisibleTo(trk)
    assert not trk.widgets["tracker_sustainer"].controls.isVisibleTo(trk)


def test_config_sets_panel_defaults(qtbot, make_station, tmp_path):
    from helios_gs.ui.qt.main_window import MainWindow

    gs = make_station([{"name": "cam", "type": "video", "device": "sim://"}])
    gs.config.ui_settings.panels = {
        "Video": {"columns": 3, "bogus": 1}, "DebugPanel": {"wrap": "yes please"},
        "Trackers": {"angle_pt": 40}}
    win = MainWindow(StationAPI(gs), settings=temp_settings(tmp_path))
    qtbot.addWidget(win)
    by = {p.title: p for p in win.panels}
    assert by["Video"].opts["columns"] == 3
    assert by["Trackers"].opts["angle_pt"] == 40
    assert by["Debug"].opts["wrap"] is False  # bad value ignored, not fatal
    assert any("bogus" in e for e in by["Video"].option_errors)
    by["Video"].set_options({"columns": 1})
    win.reset_to_defaults()
    assert by["Video"].opts["columns"] == 3  # "defaults" include the config's


def test_named_setups_save_load_export_import(qtbot, window, tmp_path):
    from helios_gs.ui.qt import setups
    from helios_gs.ui.qt.main_window import MainWindow

    win, gs = window
    tel = panel(win, "Telemetry")
    video = next(p for p in win.panels if p.title == "Video")
    win.layout_flight()
    tel.add_graph("Battery", [("telemetry.booster_telemega", "v_batt")])
    video.set_options({"columns": 1})
    win.set_font_pt(17)
    win.save_named_setup("Launch day")

    win.reset_to_defaults()
    assert video.opts["columns"] == 2 and len(tel.graphs) == 2
    win.load_named_setup("Launch day")
    assert video.opts["columns"] == 1 and tel.graphs[-1].title == "Battery"
    assert win.font_pt == 17
    assert win.setups.names() == ["Launch day"]

    # Export -> shared folder -> appears for another user / machine.
    shared = tmp_path / "shared"
    shared.mkdir()
    win.export_setup(shared / "launch.json", "Team launch")
    other = tmp_path / "other.ini"
    from PySide6.QtCore import QSettings

    gs.config.ui_settings.setups_dir = shared
    gs.config.ui_settings.default_setup = "Team launch"
    win2 = MainWindow(StationAPI(gs), settings=QSettings(str(other), QSettings.Format.IniFormat))
    qtbot.addWidget(win2)
    assert "Team launch" in win2.setups.shared()
    v2 = next(p for p in win2.panels if p.title == "Video")
    assert v2.opts["columns"] == 1  # default_setup applied on first start
    win2._fill_setups_menu()
    texts = [a.text() for a in win2.setups_menu.actions()]
    assert "Team launch" in texts and "Save current setup as…" in texts

    # Bad files are rejected with a clear error, not half-applied.
    bad = tmp_path / "bad.json"
    bad.write_text('{"format": "something else"}')
    with pytest.raises(setups.SetupError):
        setups.read_file(bad)
    doc = setups.read_file(shared / "launch.json")
    doc["version"] = 99
    with pytest.raises(setups.SetupError, match="newer"):
        setups.validate(doc)
    # A setup from an older layout version still applies its panel options.
    doc = setups.read_file(shared / "launch.json")
    doc["layout_version"] = 0
    v2.set_options({"columns": 4})
    warnings = win2.apply_setup(doc)
    assert v2.opts["columns"] == 1 and any("Dashboard" in w for w in warnings)
    win2.setups.delete("Team launch")
    win.setups.delete("Launch day")
    assert win.setups.names() == []


def test_presets_arrange_panels(qtbot, window):
    win, _gs = window
    for name, fn in win.presets().items():
        fn()
        pump(qtbot, 0.2)
        visible = [p for p in win.panels if win.panel_visible(p)]
        assert visible, name
        assert all(not d.isFloating() for d in win.docks.values())


def test_resolve_options_layers():
    from helios_gs.ui.qt.options import Opt, resolve_options

    opts = [Opt("n", "n", 2, minimum=1, maximum=4), Opt("c", "c", "a", "choice", ["a", "b"]),
            Opt("s", "s", [], "set", ["x", "y"]), Opt("b", "b", True)]
    errs: list[str] = []
    out = resolve_options(opts, {"n": 9, "c": "b"}, {"s": ["y", "gone"], "b": 1, "zzz": 0}, errors=errs)
    assert out == {"n": 4, "c": "b", "s": ["gone", "y"], "b": True}
    assert len(errs) == 2  # b=1 isn't a bool; zzz unknown


def test_plots_back_off_when_painting_is_slow(qtbot, window):
    """A slow paint (long history, thick lines) must not freeze the window: the panel
    draws fewer points per pixel and redraws less often, then recovers when fast."""
    from helios_gs.ui.qt import panels

    win, _gs = window
    tel = panel(win, "Telemetry")
    win.show_panel(tel)
    pump(qtbot, 0.5)
    assert tel.opts["line_width"] == 1  # thick lines are opt-in (much slower)
    assert tel.ds_factor == panels.DS_FACTOR_MAX
    curve = next(iter(tel.curves.values()))

    tel.plots.paint_s = 0.5  # pretend the last paint took half a second
    tel._adapt_detail()
    assert tel.ds_factor < panels.DS_FACTOR_MAX
    assert curve.opts["autoDownsampleFactor"] == tel.ds_factor
    # ...and the redraw period stretches so plots use at most ~a third of the time.
    tel.plots.paint_s = 0.3
    redraws = []
    orig = tel._redraw
    tel._redraw = lambda: (redraws.append(1), orig())
    tel._last_plot = 0
    for _ in range(20):
        tel.tick(True)
        qtbot.wait(20)
        tel.plots.paint_s = 0.3  # keep it "slow"
    assert len(redraws) <= 2

    for _ in range(10):  # fast again: detail comes back
        tel.plots.paint_s = 0.001
        tel._adapt_detail()
    assert tel.ds_factor == panels.DS_FACTOR_MAX

    tel.set_options({"line_width": 3})
    assert tel.ds_factor < panels.DS_FACTOR_MAX  # heavy lines start at lower detail
    tel.set_options({"line_width": 1})


def test_only_changed_options_are_saved(qtbot, window):
    win, _gs = window
    video = next(p for p in win.panels if p.title == "Video")
    assert video.save_state()["options"] == {}
    video.set_options({"columns": 1})
    assert video.save_state()["options"] == {"columns": 1}


def test_every_layout_fits_a_laptop_screen(qtbot, window):
    """Docked panels' minimum sizes must never force the window wider than a small laptop."""
    win, gs = window
    for name, fn in win.presets().items():
        fn()
        qtbot.wait(20)
        w, h = win.minimumSizeHint().toTuple()
        assert w <= 1280 and h <= 720, f"{name}: window minimum {w}x{h}"


def test_no_stale_tab_bars_after_switching_layouts(qtbot, window):
    from PySide6.QtWidgets import QTabBar

    win, gs = window
    for fn in list(win.presets().values()) * 2:
        fn()
        qtbot.wait(30)
        win.prune_tab_bars()
        groups = []
        for d in win.docks.values():
            tabs = win.tabifiedDockWidgets(d)
            if d.isVisible() and tabs:
                groups.append({d.windowTitle(), *(t.windowTitle() for t in tabs)})
        bars = [tb for tb in win.findChildren(QTabBar) if tb.isVisible()]
        keys = [{tb.tabText(i) for i in range(tb.count())} for tb in bars]
        assert all(k in groups for k in keys), keys
        assert len(keys) == len({frozenset(k) for k in keys})  # no duplicates
    # The surviving bars still switch tabs.
    win.layout_flight()
    qtbot.wait(30)
    win.prune_tab_bars()
    bar = next(tb for tb in win.findChildren(QTabBar) if tb.isVisible()
               and "Video" in [tb.tabText(i) for i in range(tb.count())])
    bar.setCurrentIndex([bar.tabText(i) for i in range(bar.count())].index("Video"))
    qtbot.wait(50)
    assert win.panel_visible(panel(win, "Video"))
