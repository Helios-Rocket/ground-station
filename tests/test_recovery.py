"""Recovery: coordinate formats, bearings, GPX/KML, and the Recovery panel."""

import os
import xml.etree.ElementTree as ET

import pytest

from helios_gs.recovery import Waypoint, compass, distance_bearing, fmt_coord, fmt_distance, gpx, kml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_coordinate_formats():
    assert fmt_coord(35.347123, -117.809211) == "35.34712, -117.80921"
    assert fmt_coord(35.347123, -117.809211, "ddm") == "N35° 20.827' W117° 48.553'"
    assert fmt_coord(35.347123, -117.809211, "dms") == "N35° 20' 49.6\" W117° 48' 33.2\""
    assert fmt_coord(-33.9999999, 151.0, "ddm") == "S34° 00.000' E151° 00.000'"  # rounding carries
    assert fmt_coord(-33.9999999, 151.0, "dms") == "S34° 00' 00.0\" E151° 00' 00.0\""


def test_distance_bearing_and_words():
    d, b = distance_bearing(35.0, -117.0, 35.0 + 1 / 60, -117.0)  # one nautical mile north
    assert d == pytest.approx(1852, rel=0.01) and (b < 0.01 or b > 359.99)
    d, b = distance_bearing(35.0, -117.0, 35.0, -116.99)
    assert b == pytest.approx(90, abs=0.01) and d == pytest.approx(911, rel=0.01)
    assert [compass(x) for x in (0, 44, 46, 180, 350)] == ["N", "NE", "NE", "S", "N"]
    assert fmt_distance(300) == "984 ft" and fmt_distance(3000) == "1.86 mi"
    assert fmt_distance(300, "metric") == "300 m" and fmt_distance(3000, "metric") == "3.00 km"


def test_gpx_and_kml_parse():
    wps = [Waypoint("SUSTAINER landed", 35.3, -117.8, 700.0, 1.8e9, "a < b & c"),
           Waypoint("BOOSTER predicted landing", 35.31, -117.79)]
    g = ET.fromstring(gpx(wps))
    ns = {"g": "http://www.topografix.com/GPX/1/1"}
    pts = g.findall("g:wpt", ns)
    assert len(pts) == 2 and pts[0].get("lat") == "35.3000000"
    assert pts[0].find("g:name", ns).text == "SUSTAINER landed"
    assert pts[0].find("g:desc", ns).text == "a < b & c"
    assert pts[0].find("g:time", ns).text.endswith("Z") and pts[1].find("g:ele", ns) is None
    k = ET.fromstring(kml(wps))
    coords = [c.text for c in k.iter("{http://www.opengis.net/kml/2.2}coordinates")]
    assert coords == ["-117.8000000,35.3000000,700.0", "-117.7900000,35.3100000,0.0"]


pytest.importorskip("PySide6")

from tests.test_ui_qt import panel, window  # noqa: E402, F401


def test_recovery_panel_tracks_fixes_and_saves(qtbot, window, tmp_path):  # noqa: F811
    from PySide6.QtGui import QGuiApplication

    from helios_gs.ui.qt.panel_recovery import RecoveryPanel

    win, gs = window
    rp: RecoveryPanel = panel(win, "Recovery")
    win.show_panel(rp)
    rp.set_options({"autosave": False, "use_gs_gps": False})  # measure from station.location first
    site = rp.api.station_location
    north = site["lat"] + 1609.344 / 111_195  # one mile north of the station
    t0 = 1_000_000.0
    est = {"lat": north + 0.01, "lon": site["lon"], "radius_m": 120}
    rp.ingest("vehicle.sustainer", {"phase": "drogue", "lat": north, "lon": site["lon"], "alt_agl": 900.0,
                                    "landing_est": est}, now=t0)
    rp.refresh(now=t0 + 1)
    card = rp.cards["sustainer"]
    assert card.status.text() == "LIVE"
    assert card.where.text().startswith("1.00 mi") and "N" in card.where.text()
    assert card.arrow.bearing is not None and (card.arrow.bearing < 1 or card.arrow.bearing > 359)
    assert "predicted landing" in card.detail.text()
    # Link drops during descent: the predicted landing becomes the target.
    rp.refresh(now=t0 + 30)
    assert card.status.text() == "SIGNAL LOST · PREDICTED LANDING"
    assert rp.target("sustainer", now=t0 + 30)[1] == "predicted"
    # Stale GPS is ignored; a landed stage pins to its last fix.
    bad = {"phase": "drogue", "lat": 0.0, "lon": 0.0, "stale": ["lat", "lon"]}
    rp.ingest("vehicle.sustainer", bad, now=t0 + 31)
    assert rp.fixes["sustainer"]["lat"] == north
    rp.ingest("event.flight", {"event": "landing", "vehicle": "sustainer"}, now=t0 + 32)
    rp.refresh(now=t0 + 33)
    assert card.status.text() == "LANDED"
    assert rp.cards["booster"].status.text() == "NO FIX YET" and not rp.cards["booster"].copy.isEnabled()
    # Copy in degrees + decimal minutes (with decimal for good measure).
    rp.set_options({"coords": "ddm"})
    text = rp.copy_coords("sustainer")
    assert text.startswith("SUSTAINER (landed): N") and "[" in text
    assert QGuiApplication.clipboard().text() == text
    # GPX/KML to the session folder.
    paths = rp.save_files()
    assert [p.name for p in paths] == ["recovery.gpx", "recovery.kml"]
    assert "SUSTAINER landed" in paths[0].read_text()
    assert "predicted" not in paths[0].read_text()  # landed: no predicted waypoint any more
    # A ground-station GPS fix becomes the origin.
    rp.set_options({"use_gs_gps": True})
    rp.ingest("position.radio.gs", {"lat": north, "lon": site["lon"]}, now=t0 + 33)
    rp.refresh(now=t0 + 34)
    assert card.where.text().startswith("0 ft") and rp.origin(now=t0 + 34)[1] == "your GPS"
    assert rp.origin(now=t0 + 100)[1] == "the station"  # GS fix too old


def test_recovery_autosaves_on_landing(qtbot, window):  # noqa: F811
    from pathlib import Path

    win, gs = window
    rp = panel(win, "Recovery")
    site = rp.api.station_location
    rp.ingest("vehicle.booster", {"phase": "main", "lat": site["lat"], "lon": site["lon"] + 0.01}, now=5.0)
    rp.ingest("vehicle.booster", {"phase": "landed", "lat": site["lat"], "lon": site["lon"] + 0.01}, now=6.0)
    assert (Path(rp.api.session_dir) / "recovery.gpx").exists()
