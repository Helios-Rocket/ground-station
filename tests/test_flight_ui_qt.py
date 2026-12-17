"""Map, Attitude, Gauges and Timeline panels in the full window against the simulator."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from tests.test_ui_qt import panel, pump, window  # noqa: E402, F401 - fixture re-export


def test_new_panels_present_and_render(qtbot, window):  # noqa: F811
    win, gs = window
    for title in ("Map", "Attitude", "Gauges", "Timeline"):
        p = panel(win, title)
        win.show_panel(p)
        pump(qtbot, 0.3)
        assert not p.grab().isNull()


def test_map_panel_shows_both_stages_on_the_test_map(qtbot, window):  # noqa: F811
    win, gs = window
    mp = panel(win, "Map")
    win.show_panel(mp)
    assert mp.opts["layer"] == "test-usgs_imagery.mbtiles"  # the imagery map is picked by default
    assert mp.view.store is not None and mp.view.tile_zmax == 12
    qtbot.waitUntil(lambda: {"sustainer", "booster"} <= set(mp.view.tracks), timeout=8000)
    qtbot.waitUntil(lambda: all(t.points for t in mp.view.tracks.values()), timeout=8000)
    mp.fit_all()
    assert mp.opts["follow"] == "off" and mp.follow.currentData() == "off"
    for t in mp.view.tracks.values():
        p = mp.view.to_screen(t.last["lon"], t.last["lat"])
        assert 0 <= p.x() <= mp.view.width() and 0 <= p.y() <= mp.view.height()
    mp.set_options({"follow": "sustainer", "ring_steps": "oops, 2", "dim": 50, "layer": ""})
    assert mp.follow.currentData() == "sustainer"
    assert mp.view.rings_km == [1, 2, 5, 10, 20]  # bad input -> defaults, never a crash
    assert mp.view.dim == 0.5 and mp.view.store is None
    pump(qtbot, 0.3)
    mp.set_options({"layer": "test-usgs_imagery.mbtiles"})
    assert mp.view.store is not None and mp.layer.currentData() == "test-usgs_imagery.mbtiles"
    mp.view.clear_trails()
    assert all(not t.points for t in mp.view.tracks.values())


def test_attitude_panel_tracks_both_stages(qtbot, window):  # noqa: F811
    win, gs = window
    ap = panel(win, "Attitude")
    win.show_panel(ap)
    qtbot.waitUntil(lambda: all(ap.cols[v]["nav"].att for v in ("sustainer", "booster")), timeout=8000)
    for v in ("sustainer", "booster"):
        att = ap.cols[v]["nav"].att
        assert 0 <= att["tilt_deg"] <= 180 and len(att["q"]) == 4
    ap.set_options({"layout": "stacked", "hidden": ["booster"], "camera": "chase", "navball": False})
    assert ap.cols["booster"]["nav"].isHidden() and ap.cols["sustainer"]["nav"].isHidden()
    assert not ap.cols["sustainer"]["r3"].isHidden() and ap.cols["sustainer"]["r3"].camera == "chase"
    pump(qtbot, 0.2)
    ap.set_options({"layout": "side by side", "hidden": [], "navball": True})
    assert not ap.cols["booster"]["nav"].isHidden()


def test_gauges_panel_values_units_and_editor(qtbot, window):  # noqa: F811
    from helios_gs.ui.qt.panels_flight import GaugeEditor, default_gauges

    win, gs = window
    gp = panel(win, "Gauges")
    win.show_panel(gp)
    assert len(gp.gauges) == len(default_gauges())
    alt = next(g for g in gp.gauges if g.spec["field"] == "alt_agl" and g.spec["vehicle"] == "sustainer")
    assert alt.unit == "ft" and alt.hi == pytest.approx(27_500 / 0.3048)
    qtbot.waitUntil(lambda: alt.value is not None, timeout=8000)

    gs.config.ui_settings.units = "metric"
    gp.rebuild()
    alt = next(g for g in gp.gauges if g.spec["field"] == "alt_agl" and g.spec["vehicle"] == "sustainer")
    assert alt.unit == "m" and alt.hi == pytest.approx(27_500)
    gs.config.ui_settings.units = "imperial"

    # Editor round-trips specs; blank/invalid cells are dropped, not crashes.
    specs = [{"vehicle": "sustainer", "field": "mach", "label": "M", "kind": "mach", "lo": 0.0, "hi": 3.0,
              "decimals": 2}]
    dlg = GaugeEditor(specs)
    qtbot.addWidget(dlg)
    assert dlg.specs() == specs
    dlg._add({"field": "", "label": "no field"})
    dlg._add({"vehicle": "booster", "field": "speed", "lo": "abc"})
    out = dlg.specs()
    assert len(out) == 2 and "lo" not in out[1] and out[1]["kind"] == "raw"

    gp.specs = specs
    gp.rebuild()
    assert len(gp.gauges) == 1
    state = gp.save_state()
    gp.specs = default_gauges()
    gp.restore_state(state)
    assert gp.specs == specs and len(gp.gauges) == 1
    gp.set_options({"hidden": ["sustainer"]})
    assert gp.gauges[0].isHidden()


def test_gauge_field_paths():
    from helios_gs.ui.qt.panels_flight import field_value

    st = {"alt": 5, "attitude": {"tilt_deg": 12.5}, "x": None}
    assert field_value(st, "alt") == 5
    assert field_value(st, "attitude.tilt_deg") == 12.5
    assert field_value(st, "attitude.nope") is None
    assert field_value(st, "alt.deeper") is None
    assert field_value(st, "x.y") is None


def test_timeline_mission_clock_buttons(qtbot, window):  # noqa: F811
    from PySide6.QtWidgets import QPushButton

    win, gs = window
    tp = panel(win, "Timeline")
    win.show_panel(tp)
    assert tp.fs is not None
    # The test flight is already airborne: with auto T-0 a countdown would jump straight
    # to flight at the detected liftoff (correct, tested in test_flight_state).
    gs.plugins[tp.fs].opts.t0_mode = "manual"
    buttons = {b.text(): b for b in tp.findChildren(QPushButton)}

    def mode():
        return tp.mission.get("mode")

    buttons["Recycle"].click()
    qtbot.waitUntil(lambda: mode() == "idle", timeout=4000)
    tp.secs.setValue(30)
    buttons["Countdown"].click()
    qtbot.waitUntil(lambda: mode() == "countdown", timeout=4000)
    pump(qtbot, 0.3)
    assert tp.clock.text().startswith("T−")
    buttons["Hold"].click()
    qtbot.waitUntil(lambda: mode() == "hold", timeout=4000)
    assert tp.mode.text() == "HOLD"
    buttons["Resume"].click()
    qtbot.waitUntil(lambda: mode() == "countdown", timeout=4000)
    buttons["T-0 now"].click()
    qtbot.waitUntil(lambda: mode() == "flight", timeout=4000)
    pump(qtbot, 0.3)
    assert tp.clock.text().startswith("T+")
    tp.set_options({"window": "follow", "table": False, "clock_pt": 50})
    assert tp.timeline.window == "follow" and tp.table.isHidden()
    tp.timeline.grab()


def test_timeline_table_lists_events(qtbot, window):  # noqa: F811
    win, gs = window
    tp = panel(win, "Timeline")
    win.show_panel(tp)
    # The short test flight (conftest) is already in boost: liftoff etc. are detected.
    qtbot.waitUntil(lambda: tp.table.rowCount() > 0, timeout=10_000)
    stages = {tp.table.item(r, 0).text() for r in range(tp.table.rowCount())}
    assert stages <= {"SUSTAINER", "BOOSTER"}


def test_fmt_clock():
    from helios_gs.ui.qt.panels_flight import fmt_clock

    assert fmt_clock(None) == "T  --:--:--"
    assert fmt_clock(0) == "T+ 00:00:00"
    assert fmt_clock(3725.9) == "T+ 01:02:05"
    assert fmt_clock(-59.2) == "T− 00:01:00"  # counting down shows the whole seconds remaining
    assert fmt_clock(-0.4) == "T− 00:00:01"


def test_timeline_widget_ranges(qtbot):
    from helios_gs.ui.qt.panels_flight import TimelineWidget

    w = TimelineWidget()
    qtbot.addWidget(w)
    w.resize(600, 160)
    assert w.x_range(None) == (-20.0, 60.0)
    w.mission = {"plan": [{"event": "apogee", "t": 72, "vehicle": "sustainer"}],
                 "events": [{"event": "liftoff", "vehicle": "booster", "t_plus": 0.0, "label": "Liftoff"},
                            {"event": "x", "vehicle": "other", "t_plus": 5.0}],
                 "t_plus": 10.0, "mode": "flight"}
    lo, hi = w.x_range(10.0)
    assert lo <= -20 and hi >= 82
    w.window = "follow"
    lo, hi = w.x_range(100.0)
    assert lo < 100 < hi and hi - lo == pytest.approx(w.follow_s)
    for mode in ("full", "follow"):
        w.window = mode
        w.grab()
    w.mission = {}
    w.grab()


EVS = ["liftoff", "mach1", "max_q", "burnout", "separation", "ignition", "burnout2", "apogee", "main",
       "landing"]


def crowded_mission(now=119.0):
    return {"events": [{"event": e, "vehicle": v, "t_plus": i * 0.7, "label": e.title()}
                       for i, e in enumerate(EVS[:7]) for v in ("sustainer", "booster")],
            "plan": [{"event": "apogee", "t": 72, "vehicle": "sustainer", "label": "Apogee"},
                     {"event": "apogee", "t": 23, "vehicle": "booster", "label": "Apogee"},
                     {"event": "main", "t": 110, "vehicle": "booster", "label": "Main chute"},
                     {"event": "main", "t": 430, "vehicle": "sustainer", "label": "Main chute"},
                     {"event": "landing", "t": 500, "label": "Landing"}],
            "t_plus": now, "mode": "flight"}


@pytest.mark.parametrize("size", [(380, 110), (600, 160), (1200, 240)])
@pytest.mark.parametrize("scale", ["log", "linear"])
def test_crowded_timeline_labels_never_overlap(qtbot, size, scale):
    from helios_gs.ui.qt.panels_flight import TimelineWidget

    w = TimelineWidget()
    qtbot.addWidget(w)
    w.resize(*size)
    w.scale = scale
    w.mission = crowded_mission()
    w.grab()
    rects = w.label_rects
    assert w.labels_drawn == len(rects) >= 2
    for i, a in enumerate(rects):
        assert a.left() >= 0 and a.right() <= size[0]
        for b in rects[i + 1:]:
            assert not a.intersects(b), (a, b)
    # Every event is still reachable by hovering, even without its own label.
    assert len(w._hits) == 14 + 6  # landing has no stage: one per lane


def test_log_scale_gives_the_first_seconds_room(qtbot):
    from helios_gs.ui.qt.panels_flight import TimelineWidget, fmt_tick, nice_ticks, slog

    assert slog(0) == 0 and slog(-10) == -slog(10)
    assert slog(600) - slog(300) < slog(10) - slog(0)
    w = TimelineWidget()
    qtbot.addWidget(w)
    w.resize(800, 160)
    w.mission = crowded_mission()
    w.scale = "log"
    w.grab()
    n_log = w.labels_drawn
    w.scale = "linear"
    w.grab()
    assert n_log > w.labels_drawn  # more of the early events get labels
    ticks = nice_ticks(-20, 500, lambda t: t)
    assert 0 in ticks and all(b - a >= 52 for a, b in zip(ticks, ticks[1:], strict=False))
    assert fmt_tick(0) == "T-0" and fmt_tick(120) == "T+2m" and fmt_tick(-10) == "T−10s"
    assert fmt_tick(90) == "T+1:30"


def test_next_event_readout(qtbot):
    from helios_gs.ui.qt.panels_flight import TimelineWidget

    w = TimelineWidget()
    qtbot.addWidget(w)
    w.mission = crowded_mission(now=50)
    assert w.next_event(50)["label"] == "Apogee" and w.next_event(50)["t"] == 72
    assert w.next_event(None) is None
    assert w.next_event(10_000) is None


def test_all_panels_tick_budget(qtbot, window):  # noqa: F811
    """With every panel visible and live data flowing, one UI tick stays well under a frame."""
    win, gs = window
    win.layout_mission_control()
    win.show_all()
    pump(qtbot, 2.0)
    costs = []
    for _ in range(30):
        qtbot.wait(35)
        costs.append(win.tick_cost_ms)
    costs.sort()
    median = costs[len(costs) // 2]
    assert median < 30, f"median tick {median:.1f} ms; all: {costs}"


def test_gauges_fill_the_panel(qtbot, window):  # noqa: F811
    win, gs = window
    gp = type(panel(win, "Gauges"))(panel(win, "Gauges").api)  # standalone: no scroll area
    qtbot.addWidget(gp)
    gp.show()
    gp.set_options({"columns": 0, "min_px": 100})
    n = len(gp.gauges)
    assert n == 12
    gp.resize(1500, 320)  # wide and short: one or two long rows
    assert gp.columns() in (6, 12)
    gp.resize(420, 1400)  # tall and narrow: few columns
    assert gp.columns() <= 3, (gp.width(), gp.height(), gp.minimumSizeHint())
    gp.resize(900, 600)  # balanced: the biggest gauges win (4 x 3 here)
    c = gp.columns()
    assert c in (3, 4, 6), c
    rows = -(-n // c)
    side = min(900 / c, 560 / rows)
    assert side > 120  # bigger than the old fixed ~100 px gauges
    gp.set_options({"columns": 5})
    assert gp.columns() == 5
