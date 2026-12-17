"""Sky View panel and the sun-position helper."""

import calendar
import os

import pytest

from helios_gs.core.sun import angle_between, sun_az_el

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def utc(*args):
    return calendar.timegm(args)


def test_sun_position_known_cases():
    # Solar noon at the June solstice over Mojave: due south, 90 - lat + 23.44 high.
    az, el = sun_az_el(35.35, -117.81, utc(2024, 6, 20, 19, 52, 0))
    assert abs(az - 180) < 2 and abs(el - (90 - 35.35 + 23.44)) < 0.5
    # March equinox noon at Greenwich: el = 90 - lat.
    az, el = sun_az_el(51.48, 0.0, utc(2024, 3, 20, 12, 0, 0))
    assert abs(el - (90 - 51.48)) < 0.6 and abs(az - 180) < 3
    # Sunrise in June: north of east, just above the horizon; midnight: well below.
    az, el = sun_az_el(35.35, -117.81, utc(2024, 6, 21, 13, 0, 0))
    assert 55 < az < 70 and 0 < el < 8
    assert sun_az_el(35.35, -117.81, utc(2024, 6, 21, 8, 0, 0))[1] < -20


def test_angle_between():
    assert angle_between(0, 90, 123, 90) == pytest.approx(0, abs=1e-6)
    assert angle_between(0, 0, 90, 0) == pytest.approx(90)
    assert angle_between(10, 20, 10, 50) == pytest.approx(30)
    assert angle_between(350, 0, 10, 0) == pytest.approx(20)


pytest.importorskip("PySide6")

from tests.test_ui_qt import panel, window  # noqa: E402, F401


def test_sky_panel_places_stages_trackers_and_warns(qtbot, window):  # noqa: F811
    from helios_gs.ui.qt.panel_sky import SkyPanel

    win, gs = window
    sky: SkyPanel = panel(win, "Sky")
    win.show_panel(sky)
    site = sky.site
    assert site is not None
    # A stage 10 km up, 3 km north of the station: high in the northern sky.
    north = site["lat"] + 3000 / 111_320
    sky.ingest("vehicle.sustainer", {"phase": "coast", "lat": north, "lon": site["lon"], "alt_agl": 10_000.0})
    st = sky.sky.stages["sustainer"]
    assert (st["az"] < 2 or st["az"] > 358) and 70 < st["el"] < 75 and 10_000 < st["range"] < 11_000
    # On the pad: no sky position, and the trail restarts.
    sky.ingest("vehicle.booster", {"phase": "pad", "lat": site["lat"], "lon": site["lon"], "alt_agl": 0})
    assert "booster" not in sky.sky.stages
    sky.ingest("tracker.tracker_a", {"az": 2.0, "el": 70.0, "target": [st["az"], st["el"]]})
    sky.ingest("tracker.tracker_b", {"az": None, "el": None, "target": None})
    assert sky.sky.trackers["tracker_a"]["target"] is not None
    # Put the sun right behind the rocket: both get keep-out warnings.
    sky.sky.sun = (st["az"], st["el"] + 4)
    warn = sky.check()
    assert any("from the sun" in w and "SUSTAINER" in w for w in warn)
    assert any(w.startswith("☀") and "pointing" in w for w in warn)
    sky.set_options({"keepout": 2})
    assert sky.check() == []
    sky.sky.resize(400, 400)
    img = sky.sky.grab().toImage()  # paints without errors, rocket dot drawn near the zenith
    assert img.width() == 400
    p = sky.sky.to_xy(st["az"], st["el"])
    assert 180 < p.x() < 220 and p.y() < 200
    sky.set_options({"east_left": True})
    assert sky.sky.to_xy(90, 0).x() < sky.sky.to_xy(270, 0).x()
