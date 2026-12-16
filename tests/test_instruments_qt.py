"""Navball, 3D rocket, gauges and the offline map widget: correctness and render speed."""

import math
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from helios_gs.core.attitude import attitude_message, from_tilt, q_matrix  # noqa: E402
from tests.conftest import make_mbtiles  # noqa: E402

FAR = (-117.807167, 35.353333)


def rgb_at(img, x, y):
    c = img.pixelColor(x, y)
    return c.red(), c.green(), c.blue()


def is_sky(rgb):
    r, g, b = rgb
    return b > r + 20


def is_ground(rgb):
    r, g, b = rgb
    return r > b + 20


# ---------------------------------------------------------------- navball
def test_navball_texture_layout(qapp):
    from helios_gs.ui.qt.instruments import TEX_H, TEX_W, navball_texture

    tex = navball_texture()
    assert tex.shape == (TEX_H, TEX_W, 3) and tex.dtype == np.uint8
    assert is_sky(tex[TEX_H // 4 + 7, 40]) and is_ground(tex[3 * TEX_H // 4 + 7, 40])
    assert navball_texture() is tex  # cached


def test_navball_vertical_shows_sky_in_the_middle(qapp):
    from helios_gs.ui.qt.instruments import NavballRenderer

    r = NavballRenderer(201)
    img = r.render(from_tilt(0, 0, 0))  # nose straight up: looking at the zenith
    assert is_sky(rgb_at(img, 100, 100))
    img = r.render(from_tilt(180, 0, 0))  # nose straight down
    assert is_ground(rgb_at(img, 100, 100))
    # Outside the ball is transparent.
    assert img.pixelColor(0, 0).alpha() == 0


@pytest.mark.parametrize("tilt,heading,roll", [(30, 0, 0), (60, 90, 45), (89, 200, -120), (120, 300, 10)])
def test_navball_pixels_match_attitude(qapp, tilt, heading, roll):
    """Each pixel shows the world direction its body ray points at: sky above the horizon."""
    from helios_gs.ui.qt.instruments import NavballRenderer

    s = 161
    r = NavballRenderer(s)
    # Plain two-colour skin (blue above the horizon, red below), so lines/labels can't interfere.
    tex = np.zeros_like(r.tex)
    tex[: tex.shape[0] // 2] = (0, 0, 255)
    tex[tex.shape[0] // 2:] = (255, 0, 0)
    r.tex = tex
    q = from_tilt(tilt, heading, roll)
    img = r.render(q)
    R = np.array(q_matrix(q))
    c = (s - 1) / 2
    checked = 0
    for px, py in [(80, 30), (80, 130), (30, 80), (130, 80), (55, 55), (105, 105), (80, 80)]:
        u, v = (px - c) / (s / 2), (c - py) / (s / 2)
        z = math.sqrt(max(0.0, 1 - u * u - v * v))
        up = (R @ np.array([v, u, z]))[2]  # body (screen-up=+X, right=+Y, out=+Z) -> ENU
        if abs(up) < 0.05:
            continue  # on the horizon
        rgb = rgb_at(img, px, py)
        assert (is_sky if up > 0 else is_ground)(rgb), (px, py, up, rgb)
        checked += 1
    assert checked >= 5


def test_navball_render_is_fast(qapp):
    from helios_gs.ui.qt.instruments import NavballRenderer

    r = NavballRenderer(320)
    q = from_tilt(10, 0, 0)
    r.render(q)
    t0 = time.perf_counter()
    for i in range(20):
        r.render(from_tilt(10 + i, 3 * i, i))
    ms = (time.perf_counter() - t0) / 20 * 1000
    assert ms < 20, f"navball render {ms:.1f} ms"


def test_navball_widget_paints_all_states(qtbot):
    from helios_gs.ui.qt.instruments import NavballWidget

    w = NavballWidget()
    qtbot.addWidget(w)
    w.resize(260, 300)
    w.grab()  # no data yet
    w.set_state(attitude_message(from_tilt(20, 45, 10), "test"), (10.0, 20.0, 300.0))
    img = w.grab().toImage()
    assert not img.isNull()
    w.set_state(attitude_message(from_tilt(20, 45, 10), "test"), (0.0, 0.0, 0.0))  # zero velocity
    w.grab()
    w.resize(40, 40)  # tiny: must not crash
    w.grab()


# ----------------------------------------------------------------- 3D view
def test_rocket_mesh_is_sane():
    from helios_gs.ui.qt.instruments import rocket_mesh

    for kind in ("sustainer", "booster"):
        verts, faces = rocket_mesh(kind)
        assert verts.ndim == 2 and verts.shape[1] == 3
        assert faces and all(max(idx) < len(verts) for idx, _ in faces)
        assert verts[:, 2].max() > verts[:, 2].min()  # has length along the nose (+Z) axis


def test_rocket3d_paints_and_is_fast(qtbot):
    from helios_gs.ui.qt.instruments import Rocket3DWidget

    for camera in ("world", "chase"):
        w = Rocket3DWidget("sustainer")
        qtbot.addWidget(w)
        w.camera = camera
        w.resize(300, 300)
        w.grab()  # no attitude yet
        att = attitude_message(from_tilt(15, 30, 0), "test")
        w.set_state(att, (5.0, 5.0, 200.0), 1500.0, burning=True)
        w.grab()
        t0 = time.perf_counter()
        for i in range(10):
            w.set_state(attitude_message(from_tilt(10 + i, i * 10, i * 5), "t"), (1.0, 2.0, 100.0), 10.0 * i)
            w.grab()
        ms = (time.perf_counter() - t0) / 10 * 1000
        assert ms < 40, f"3D view {ms:.1f} ms"


# ------------------------------------------------------------------ gauges
def test_arc_gauge_peak_and_clamp(qtbot):
    from helios_gs.ui.qt.instruments import ArcGauge

    g = ArcGauge("Alt", "ft", 0, 100)
    qtbot.addWidget(g)
    g.resize(150, 150)
    for v in (10, 50, 30, None, 20):
        g.set_value(v)
        g.grab()
    assert g.peak == 50 and g.value == 20
    assert g._frac(-10) == 0 and g._frac(1e9) == 1 and g._frac(50) == 0.5
    g.reset_peak()
    assert g.peak is None
    g.warn, g.danger = 70, 90
    g.set_value(95)
    g.grab()
    flat = ArcGauge("x", lo=5, hi=5)  # degenerate range must not divide by zero
    qtbot.addWidget(flat)
    flat.set_value(5)
    flat.grab()


# --------------------------------------------------------------------- map
@pytest.fixture
def store(tmp_path, qapp):
    from helios_gs.maps.tiles import TileStore

    path = make_mbtiles(tmp_path / "m.mbtiles", "#ff0000", zooms=range(9, 13), radius=2)
    s = TileStore(path)
    yield s
    s.close()


def make_view(qtbot, store, w=400, h=300):
    from helios_gs.ui.qt.mapview import MapView

    v = MapView(store)
    qtbot.addWidget(v)
    v.resize(w, h)
    v.dim = 0.0
    v.show_rings = False
    return v


def test_map_projection_round_trip(qtbot, store):
    from PySide6.QtCore import QPointF

    v = make_view(qtbot, store)
    v.set_view(*FAR, 12)
    c = v.to_screen(*FAR)
    assert (c.x(), c.y()) == pytest.approx((200, 150))
    for px, py in [(0, 0), (399, 299), (123, 45)]:
        lon, lat = v.to_lonlat(QPointF(px, py))
        p = v.to_screen(lon, lat)
        assert (p.x(), p.y()) == pytest.approx((px, py), abs=1e-6)
    # East is right, north is up.
    e = v.to_screen(FAR[0] + 0.01, FAR[1])
    n = v.to_screen(FAR[0], FAR[1] + 0.01)
    assert e.x() > 200 and n.y() < 150


def test_map_zoom_clamped(qtbot, store):
    v = make_view(qtbot, store)
    v.set_view(*FAR, 99)
    assert v.zoom == v.max_zoom
    v.set_view(0, 89, 0)
    assert v.zoom == v.min_zoom and v.lat <= 85


def test_map_loads_tiles_in_background(qtbot, store):
    v = make_view(qtbot, store)
    v.set_view(*FAR, 11)
    v.show()
    v.grab()
    qtbot.waitUntil(lambda: len(v.cache) > 0, timeout=3000)
    img = v.grab().toImage()
    r, g, b = rgb_at(img, 200, 150)
    assert r > 200 and g < 60 and b < 60, (r, g, b)  # the red test tile


def test_map_overzoom_uses_parent_tiles(qtbot, store):
    """Beyond the file's max zoom, the deepest tile is scaled up (no blank map)."""
    v = make_view(qtbot, store)
    v.set_view(*FAR, 15)  # store has z9..12 only
    v.show()
    v.grab()
    qtbot.waitUntil(lambda: len(v.cache) > 0, timeout=3000)
    r, g, b = rgb_at(v.grab().toImage(), 200, 150)
    assert r > 200 and g < 60, (r, g, b)


def test_map_without_store_draws_grid(qtbot):
    from helios_gs.ui.qt.mapview import MapView, open_store

    assert open_store(None) is None and open_store("/no/such/file.mbtiles") is None
    v = MapView(None)
    qtbot.addWidget(v)
    v.resize(300, 200)
    v.grab()


def test_map_vehicle_tracks_and_follow(qtbot, store):
    from PySide6.QtGui import QColor

    v = make_view(qtbot, store)
    v.pad = {"lat": FAR[1], "lon": FAR[0], "alt_m": 620}
    v.station = {"lat": FAR[1] - 0.003, "lon": FAR[0] + 0.002, "alt_m": 620}
    t = 1000.0
    for i in range(20):
        t += 1
        v.update_vehicle("sustainer", {"lat": FAR[1] + i * 0.001, "lon": FAR[0] + i * 0.002,
                                       "alt_agl": i * 100.0, "t": t}, QColor("#42a5f5"), "SUS")
        v.update_vehicle("booster", {"lat": FAR[1] - i * 0.0005, "lon": FAR[0], "alt_agl": 50.0, "t": t},
                         QColor("#ffa726"), "BOO")
    assert len(v.tracks["sustainer"].points) == 20
    # Same position again: no new trail point.
    v.update_vehicle("booster", {"lat": FAR[1] - 19 * 0.0005, "lon": FAR[0], "t": t + 5},
                     QColor("#ffa726"), "BOO")
    assert len(v.tracks["booster"].points) == 20
    # No fix: kept as last state, no point added.
    v.update_vehicle("booster", {"lat": None, "lon": None, "t": t + 6}, QColor("#ffa726"), "BOO")
    assert len(v.tracks["booster"].points) == 20

    v.follow = "both"
    v.update_vehicle("booster", {"lat": FAR[1], "lon": FAR[0] - 0.05, "t": t + 7}, QColor("#ffa726"), "BOO")
    v.apply_follow()
    for lon, lat in v.follow_points() + [(FAR[0], FAR[1])]:
        p = v.to_screen(lon, lat)
        assert 0 <= p.x() <= v.width() and 0 <= p.y() <= v.height()
    v.follow = "sustainer"
    v.apply_follow()
    last = v.tracks["sustainer"].last
    assert (v.lon, v.lat) == pytest.approx((last["lon"], last["lat"]))
    z = v.zoom
    v.follow = "off"
    v.set_view(0, 0, 5)
    v.apply_follow()
    assert (v.lon, v.lat, v.zoom) == (0, 0, 5) and z != 5
    v.trackers["t1"] = {"az_deg": 45.0, "el_deg": 30.0, "color": "#42a5f5"}
    v.markers.append((FAR[0], FAR[1], "SUS Apogee", QColor("#42a5f5")))
    v.set_view(*FAR, 13)
    v.grab()  # everything drawn without errors
    v.clear_trails()
    assert all(not tr.points for tr in v.tracks.values())


def test_map_fit_covers_points(qtbot, store):
    v = make_view(qtbot, store, 500, 400)
    pts = [(FAR[0] - 0.3, FAR[1] - 0.2), (FAR[0] + 0.4, FAR[1] + 0.1), FAR]
    v.fit(pts)
    for lon, lat in pts:
        p = v.to_screen(lon, lat)
        assert 0 <= p.x() <= 500 and 0 <= p.y() <= 400
    v.fit([FAR])  # one point: center on it
    assert (v.lon, v.lat) == pytest.approx(FAR)
    v.fit([])  # nothing: unchanged
    assert (v.lon, v.lat) == pytest.approx(FAR)


def test_map_paint_is_fast_with_long_trails(qtbot, store):
    from PySide6.QtGui import QColor

    v = make_view(qtbot, store, 800, 600)
    v.set_view(*FAR, 11)
    v.show()
    v.grab()
    qtbot.waitUntil(lambda: len(v.cache) > 4, timeout=3000)
    t = 0.0
    for i in range(6000):  # 50 min of points at 2 Hz
        t += 0.5
        a = i / 300
        v.update_vehicle("sustainer", {"lat": FAR[1] + 0.05 * math.sin(a), "lon": FAR[0] + 0.05 * math.cos(a),
                                       "alt_agl": 1000.0, "t": t}, QColor("#42a5f5"), "SUS")
    t0 = time.perf_counter()
    for _ in range(10):
        v.grab()
    ms = (time.perf_counter() - t0) / 10 * 1000
    assert ms < 60, f"map paint {ms:.1f} ms"


def test_tile_loader_handles_bad_data(qtbot, tmp_path, qapp):
    from helios_gs.maps.tiles import TileStore
    from helios_gs.ui.qt.mapview import TileLoader

    s = TileStore(tmp_path / "bad.mbtiles", create=True)
    s.put(5, 1, 1, b"not an image")
    got = []
    loader = TileLoader(s)
    loader.loaded.connect(lambda k, img: got.append((k, img)))
    loader.request((5, 1, 1))
    loader.request((5, 1, 1))  # duplicate request is ignored while pending
    loader.request((5, 2, 2))  # absent
    qtbot.waitUntil(lambda: len(got) == 2, timeout=3000)
    assert all(img is None for _, img in got)
    loader.stop()
    s.close()


def test_find_maps(tmp_path):
    from helios_gs.ui.qt.mapview import find_maps

    assert find_maps(tmp_path / "none") == []
    (tmp_path / "b.mbtiles").write_bytes(b"")
    (tmp_path / "a.mbtiles").write_bytes(b"")
    (tmp_path / "x.txt").write_bytes(b"")
    assert [p.name for p in find_maps(tmp_path)] == ["a.mbtiles", "b.mbtiles"]
