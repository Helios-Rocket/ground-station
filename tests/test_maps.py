"""Offline maps: Web Mercator math, MBTiles storage, tile planning, fetching, CLI."""

import math
import sqlite3
import threading

import pytest

from helios_gs.maps import tiles as T
from helios_gs.tools import maps as cli

FAR = T.FAR_CENTER


# ------------------------------------------------------------------ math
@pytest.mark.parametrize("lon,lat", [(0, 0), (FAR[0], FAR[1]), (179.9, 84.0), (-179.9, -84.0), (12.5, -33.9)])
@pytest.mark.parametrize("z", [0, 5, 12, 16, 18.5])
def test_world_round_trip(lon, lat, z):
    x, y = T.lonlat_to_world(lon, lat, z)
    lon2, lat2 = T.world_to_lonlat(x, y, z)
    assert lon2 == pytest.approx(lon, abs=1e-9)
    assert lat2 == pytest.approx(lat, abs=1e-9)


def test_world_known_points():
    assert T.lonlat_to_world(0, 0, 0) == pytest.approx((128, 128))
    assert T.lonlat_to_world(-180, T.MAX_LAT, 1) == pytest.approx((0, 0), abs=1e-6)
    # North is up: larger latitude -> smaller y.
    assert T.lonlat_to_world(0, 10, 3)[1] < T.lonlat_to_world(0, 0, 3)[1]


def test_lat_is_clamped_at_poles():
    x, y = T.lonlat_to_world(0, 90, 2)
    assert math.isfinite(y) and y == pytest.approx(0, abs=1e-6)


def test_lonlat_to_tile_matches_known_tile():
    # Standard slippy-map example: tile containing FAR at z12 (OSM convention).
    z = 12
    x, y = T.lonlat_to_tile(FAR[0], FAR[1], z)
    n = 2 ** z
    assert x == int((FAR[0] + 180) / 360 * n)
    lat_r = math.radians(FAR[1])
    assert y == int((1 - math.asinh(math.tan(lat_r)) / math.pi) / 2 * n)


def test_meters_per_pixel_and_offset():
    # ~156 km/px at z0 on the equator; halves each zoom; shrinks with cos(lat).
    assert T.meters_per_pixel(0, 0) == pytest.approx(156543, rel=1e-3)
    assert T.meters_per_pixel(0, 1) == pytest.approx(T.meters_per_pixel(0, 0) / 2)
    assert T.meters_per_pixel(60, 5) == pytest.approx(T.meters_per_pixel(0, 5) / 2, rel=1e-6)
    lon, lat = T.offset_lonlat(FAR[0], FAR[1], 1000, 2000)
    assert lat - FAR[1] == pytest.approx(2000 / 111_320)
    assert lon > FAR[0]
    # 1 km east is ~1 km in pixels at that zoom.
    z = 14
    x0, _ = T.lonlat_to_world(FAR[0], FAR[1], z)
    x1, _ = T.lonlat_to_world(lon, FAR[1], z)
    assert (x1 - x0) * T.meters_per_pixel(FAR[1], z) == pytest.approx(1000, rel=0.01)


def test_providers_have_xyz_placeholders():
    for p in T.PROVIDERS.values():
        assert all(k in p.url for k in ("{z}", "{x}", "{y}"))
        assert p.url.format(z=1, x=2, y=3).count("{") == 0
        assert p.url.startswith("https://")
        assert "public domain" in p.attribution
        assert 10 <= p.max_zoom <= 20


# --------------------------------------------------------------- MBTiles
def test_store_put_get_and_tms_flip(tmp_path):
    path = tmp_path / "m.mbtiles"
    s = T.TileStore(path, create=True)
    s.put(3, 1, 2, b"abc")
    s.put_many([(3, 2, 2, b"de"), (4, 0, 0, b"f")])
    assert s.get(3, 1, 2) == b"abc"
    assert s.has(3, 2, 2) and not s.has(3, 2, 3)
    assert s.get(9, 9, 9) is None
    s.set_metadata(name="x", minzoom=3)
    assert s.metadata() == {"name": "x", "minzoom": "3"}
    assert s.stats() == {3: (2, 5), 4: (1, 1)}
    assert s.zoom_range() == (3, 4)
    s.put(3, 1, 2, b"new")  # replace
    assert s.get(3, 1, 2) == b"new"
    s.close()
    # On disk the row is in TMS order (y flipped) for interop with other MBTiles tools.
    db = sqlite3.connect(path)
    assert db.execute("SELECT tile_row FROM tiles WHERE zoom_level=3 AND tile_column=1").fetchone() == (5,)
    db.close()


def test_store_missing_file_raises_helpfully(tmp_path):
    with pytest.raises(FileNotFoundError, match="helios-maps"):
        T.TileStore(tmp_path / "nope.mbtiles")


def test_store_empty_zoom_range(tmp_path):
    s = T.TileStore(tmp_path / "e.mbtiles", create=True)
    assert s.zoom_range() is None and s.stats() == {}


def test_store_concurrent_access(tmp_path):
    s = T.TileStore(tmp_path / "c.mbtiles", create=True)
    errors = []

    def writer(k):
        try:
            for i in range(50):
                s.put(10, k, i, bytes([k, i]))
                assert s.get(10, k, i) == bytes([k, i])
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    ts = [threading.Thread(target=writer, args=(k,)) for k in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert s.stats()[10][0] == 300


# -------------------------------------------------------------- planning
def test_plan_no_duplicates_and_within_radius():
    rings = (T.Ring(8, 10, 50.0), T.Ring(10, 12, 10.0))  # overlapping z10
    tiles = list(T.plan_tiles(FAR, rings))
    assert len(tiles) == len(set(tiles))
    assert {z for z, _, _ in tiles} == {8, 9, 10, 11, 12}
    # The pad's own tile is always included at every zoom.
    for z in range(8, 13):
        assert (z, *T.lonlat_to_tile(FAR[0], FAR[1], z)) in tiles
    # Every z12 tile is within ~10 km (+ one tile diagonal) of the pad.
    diag_m = math.hypot(256, 256) * T.meters_per_pixel(FAR[1], 12)
    for z, x, y in tiles:
        if z == 12:
            lon, lat = T.world_to_lonlat((x + 0.5) * 256, (y + 0.5) * 256, z)
            dx = (lon - FAR[0]) * 111_320 * math.cos(math.radians(FAR[1]))
            dy = (lat - FAR[1]) * 111_320
            assert math.hypot(dx, dy) <= 10_000 + diag_m


def test_plan_circle_smaller_than_square():
    ring = (T.Ring(13, 13, 30.0),)
    n = len(list(T.plan_tiles(FAR, ring)))
    side_tiles = 2 * 30_000 / (256 * T.meters_per_pixel(FAR[1], 13))
    assert n < (side_tiles + 2) ** 2
    assert n > math.pi / 4 * side_tiles ** 2 * 0.9


def test_plan_respects_max_zoom():
    tiles = list(T.plan_tiles(FAR, T.DEFAULT_RINGS, max_zoom=13))
    assert max(z for z, _, _ in tiles) == 13


def test_far_preset_is_big_enough_for_80k_ft():
    """The default covers the recovery area for drift from ~80,000 ft at useful detail."""
    center, rings = T.PRESETS["far"]
    tiles = list(T.plan_tiles(center, rings))
    assert 3000 < len(tiles) < 15000  # a large but practical download (~150 MB)
    # >= 80 km of coverage at z12 (~38 m/px) and >= 25 km at z15 (~5 m/px)
    by = {r.z_max: r.radius_km for r in rings}
    assert by[12] >= 80 and by[15] >= 25
    assert max(z for z, _, _ in tiles) == 16


# --------------------------------------------------------------- fetching
class FakeServer:
    def __init__(self, missing=(), flaky=None):
        self.missing = set(missing)
        self.flaky = dict(flaky or {})  # url -> failures before success
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, url):
        with self.lock:
            self.calls.append(url)
            if self.flaky.get(url, 0) > 0:
                self.flaky[url] -= 1
                raise OSError("connection reset")
        if url in self.missing:
            return None
        return url.encode()


URL = "https://t/{z}/{x}/{y}"


def test_fetch_downloads_everything(tmp_path):
    s = T.TileStore(tmp_path / "f.mbtiles", create=True)
    tiles = list(T.plan_tiles(FAR, (T.Ring(6, 9, 40.0),)))
    srv = FakeServer()
    seen = []
    res = T.fetch_tiles(s, URL, tiles, workers=4, max_rps=0, getter=srv, progress=seen.append)
    assert res.downloaded == len(tiles) == res.planned
    assert res.failed == res.missing == res.skipped == 0
    for z, x, y in tiles:
        assert s.get(z, x, y) == URL.format(z=z, x=x, y=y).encode()
    assert seen and res.bytes == sum(len(URL.format(z=z, x=x, y=y)) for z, x, y in tiles)


def test_fetch_is_resumable(tmp_path):
    s = T.TileStore(tmp_path / "r.mbtiles", create=True)
    tiles = [(5, i, 3) for i in range(10)]
    for t in tiles[:4]:
        s.put(*t, b"old")
    srv = FakeServer()
    res = T.fetch_tiles(s, URL, tiles, max_rps=0, getter=srv)
    assert res.skipped == 4 and res.downloaded == 6
    assert len(srv.calls) == 6
    assert s.get(5, 0, 3) == b"old"


def test_fetch_handles_404_and_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(T.time, "sleep", lambda s: None)  # no backoff delays in tests
    s = T.TileStore(tmp_path / "x.mbtiles", create=True)
    tiles = [(4, i, 0) for i in range(6)]
    urls = [URL.format(z=z, x=x, y=y) for z, x, y in tiles]
    srv = FakeServer(missing={urls[0]}, flaky={urls[1]: 2, urls[2]: 99})
    res = T.fetch_tiles(s, URL, tiles, max_rps=0, retries=3, getter=srv)
    assert res.missing == 1 and res.failed == 1 and res.downloaded == 4
    assert not s.has(4, 0, 0) and s.has(4, 1, 0) and not s.has(4, 2, 0)
    assert srv.calls.count(urls[1]) == 3 and srv.calls.count(urls[2]) == 4


def test_fetch_rate_limit(tmp_path):
    s = T.TileStore(tmp_path / "rl.mbtiles", create=True)
    import time

    t0 = time.monotonic()
    T.fetch_tiles(s, URL, [(3, i, 0) for i in range(6)], workers=6, max_rps=40, getter=FakeServer())
    assert time.monotonic() - t0 >= 5 / 40 * 0.9  # 6 requests need >= 5 gaps


def test_fetch_stop(tmp_path):
    s = T.TileStore(tmp_path / "st.mbtiles", create=True)
    stop = threading.Event()
    stop.set()
    res = T.fetch_tiles(s, URL, [(3, i, 0) for i in range(8)], max_rps=0, getter=FakeServer(), stop=stop)
    assert res.downloaded == 0 and s.stats() == {}


# ------------------------------------------------------------------- CLI
def test_cli_plan_and_providers(capsys):
    assert cli.main(["providers"]) == 0
    assert "usgs_imagery" in capsys.readouterr().out
    assert cli.main(["plan", "--preset", "far-small"]) == 0
    out = capsys.readouterr().out
    assert "total" in out and "z15" in out


def test_cli_fetch_and_info(tmp_path, monkeypatch, capsys):
    srv = FakeServer()
    monkeypatch.setattr(T, "http_get", srv)
    real = T.fetch_tiles

    def fast(*a, **k):
        k["getter"], k["max_rps"] = srv, 0
        return real(*a, **k)

    monkeypatch.setattr(cli, "fetch_tiles", fast)
    out = tmp_path / "m.mbtiles"
    rc = cli.main(["fetch", "--preset", "far-small", "--max-zoom", "9", "--out", str(out),
                   "--url", "https://example/{z}/{x}/{y}"])
    assert rc == 0 and out.is_file()
    s = T.TileStore(out)
    meta = s.metadata()
    assert meta["provider"] == "usgs_imagery" and meta["maxzoom"] == "9"
    assert s.zoom_range() == (5, 9)
    s.close()
    capsys.readouterr()
    assert cli.main(["info", str(out)]) == 0
    assert "z9" in capsys.readouterr().out


def test_cli_custom_center():
    args = cli.build_parser().parse_args(["plan", "--center", "32.99,-106.97", "--radius-km", "5"])
    center, rings = cli._rings(args)
    assert center == pytest.approx((-106.97, 32.99))
    assert rings
