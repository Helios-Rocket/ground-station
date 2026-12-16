"""Themes, units switching and the mission header."""

import os
import time
import types

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from tests.test_ui_qt import panel, pump, temp_settings, window  # noqa: E402, F401


def test_theme_tokens_parse(qapp):
    from helios_gs.ui.qt import theme

    for name, t in theme.THEMES.items():
        theme.apply(qapp, name)
        assert theme.current().name == name
        for token in ("bg", "panel", "raised", "border", "text", "muted", "faint", "accent", "ok",
                      "warn", "bad", "track", "plot_bg"):
            assert theme.color(token).isValid(), (name, token)
        assert "QTabBar::tab:selected" in theme.stylesheet(t)
    # Readable: text contrasts with the panel background in every theme.
    for t in theme.THEMES.values():
        from PySide6.QtGui import QColor

        assert abs(QColor(t.text).lightness() - QColor(t.panel).lightness()) > 150
    theme.apply(qapp, "nonsense")
    assert theme.current().name == "dark"


def test_switch_theme_and_units_live(qtbot, window):  # noqa: F811
    win, gs = window
    for name in ("light", "sunlight", "dark"):
        win.set_theme(name)
        assert win.theme_name == name
        pump(qtbot, 0.15)
        for p in win.panels:
            win.show_panel(p)
            p.grab()
        win.header.grab()
    assert win.settings.value("window/theme") == "dark"

    gp = panel(win, "Gauges")
    win.set_units("metric")
    assert gs.config.ui_settings.units == "metric"
    assert any(g.unit == "m" for g in gp.gauges)
    win.set_units("bogus")  # ignored
    assert gs.config.ui_settings.units == "metric"
    win.set_units("imperial")
    assert any(g.unit == "ft" for g in gp.gauges)
    assert win.settings.value("window/units") == "imperial"


def test_theme_and_units_persist(qtbot, make_station, tmp_path):
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.main_window import MainWindow

    gs = make_station([])
    gs.start()
    settings = temp_settings(tmp_path)
    win = MainWindow(StationAPI(gs), settings=settings)
    qtbot.addWidget(win)
    win.set_theme("light")
    win.set_units("metric")
    win.close()
    gs.config.ui_settings.units = "imperial"
    win2 = MainWindow(StationAPI(gs), settings=settings)
    qtbot.addWidget(win2)
    assert win2.theme_name == "light" and gs.config.ui_settings.units == "metric"
    win2.set_theme(None)  # back to the configured theme, forget the override
    assert win2.theme_name == "dark" and settings.value("window/theme") is None


class _Sub:
    def drain(self):
        return []


def fake_api(**kw):
    base = dict(subscribe=lambda *a, **k: _Sub(), logo_path=None, mission_name="Helios",
                station_name="GS", uptime_s=3725.0, session_dir="/rec",
                ui_settings=types.SimpleNamespace(units="imperial"))
    base.update(kw)
    return types.SimpleNamespace(**base)


@pytest.mark.parametrize("mode", ["idle", "countdown", "hold", "flight"])
@pytest.mark.parametrize("width", [700, 1100, 1900])
def test_header_paints_every_state(qtbot, mode, width):
    from helios_gs.ui.qt.header import HeaderBar

    h = HeaderBar(fake_api())
    qtbot.addWidget(h)
    h.resize(width, HeaderBar.HEIGHT)
    h.grab()  # nothing yet
    now = time.time()
    h.mission = {"mode": mode, "t0": now + (30 if mode == "countdown" else -5), "hold_left_s": 12,
                 "t_plus": -12 if mode == "hold" else None}
    h.vehicles = {"sustainer": {"alt_agl": 1234.0, "speed": 99.0, "phase": "boost", "stale": []},
                  "booster": {"alt_agl": None, "lat": None}}
    for go in (True, False, None):
        h.tick(go, "detail")
        h.grab()


def test_header_clock_and_clicks(qtbot):
    from PySide6.QtCore import QPointF

    from helios_gs.ui.qt.header import HeaderBar

    h = HeaderBar(fake_api())
    qtbot.addWidget(h)
    h.resize(1600, HeaderBar.HEIGHT)
    h.mission = {"mode": "countdown", "t0": time.time() + 10}
    assert -10.5 < h.t_plus() < -9
    h.mission = {"mode": "idle", "t_plus": None}
    assert h.t_plus() is None
    clicked = []
    h.on_click = {"clock": lambda: clicked.append("clock"), "go": lambda: clicked.append("go"),
                  "stage": lambda: clicked.append("stage")}
    h.grab()
    keys = {k for _, k in h._hits}
    assert {"clock", "go", "rec", "stage:sustainer", "stage:booster"} <= keys
    for r, _key in h._hits:
        h.mousePressEvent(types.SimpleNamespace(position=lambda r=r: QPointF(r.center())))
    assert clicked.count("stage") == 2 and "clock" in clicked and "go" in clicked
    assert h.hit(QPointF(-5, -5)) is None


def test_header_logo(qtbot, tmp_path):
    from PySide6.QtGui import QColor, QImage

    from helios_gs.ui.qt.header import HeaderBar

    img = QImage(200, 100, QImage.Format.Format_ARGB32)
    img.fill(QColor("#ff00ff"))
    path = tmp_path / "logo.png"
    img.save(str(path))
    h = HeaderBar(fake_api(logo_path=str(path)))
    qtbot.addWidget(h)
    assert h._logo is not None and h._logo.height() == 40
    h.resize(1200, HeaderBar.HEIGHT)
    out = h.grab().toImage()
    assert out.pixelColor(30, 29).name() == "#ff00ff"
    bad = HeaderBar(fake_api(logo_path=str(tmp_path / "missing.png")))  # falls back to the mark
    qtbot.addWidget(bad)
    assert bad._logo is None
    bad.grab()
