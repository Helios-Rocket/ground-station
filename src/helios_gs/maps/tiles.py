"""Offline map tiles: Web-Mercator math, an MBTiles store, providers and a fetcher.

Maps are stored as one **MBTiles** file (SQLite; the standard format read by
QGIS, MapLibre, etc.): easy to copy between laptops, no network at the launch
site. Fill it once with ``uv run helios-maps fetch`` (see :mod:`helios_gs.tools.maps`).

Default provider: **USGS National Map** imagery: US-government public domain,
so bulk download for offline use is permitted (we still rate-limit politely).
OpenStreetMap's own tile servers forbid bulk downloads, so they are not offered.
"""

from __future__ import annotations

import concurrent.futures as cf
import math
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

TILE_SIZE = 256
MAX_LAT = 85.05112878
USER_AGENT = "helios-ground-station-tile-fetcher/1.0 (offline amateur-rocketry ground station)"


# ----------------------------------------------------------------- mercator
def lonlat_to_world(lon: float, lat: float, z: float) -> tuple[float, float]:
    """Global pixel coordinates at zoom ``z`` (may be fractional)."""
    lat = max(-MAX_LAT, min(MAX_LAT, lat))
    n = TILE_SIZE * 2.0 ** z
    x = (lon + 180.0) / 360.0 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def world_to_lonlat(x: float, y: float, z: float) -> tuple[float, float]:
    n = TILE_SIZE * 2.0 ** z
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    x, y = lonlat_to_world(lon, lat, z)
    m = 2 ** z - 1
    return min(m, max(0, int(x // TILE_SIZE))), min(m, max(0, int(y // TILE_SIZE)))


def meters_per_pixel(lat: float, z: float) -> float:
    return 156543.03392 * math.cos(math.radians(lat)) / 2.0 ** z


def offset_lonlat(lon: float, lat: float, east_m: float, north_m: float) -> tuple[float, float]:
    """Small-offset approximation (fine for map planning within ~100 km)."""
    dlat = north_m / 111_320.0
    dlon = east_m / (111_320.0 * math.cos(math.radians(lat)))
    return lon + dlon, lat + dlat


# -------------------------------------------------------------- providers
@dataclass(frozen=True)
class Provider:
    name: str
    url: str  # {z} {x} {y} placeholders (XYZ / Google scheme)
    attribution: str
    max_zoom: int
    format: str = "jpg"
    description: str = ""


PROVIDERS: dict[str, Provider] = {p.name: p for p in (
    Provider("usgs_imagery",
             "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}",
             "USGS The National Map: Orthoimagery (public domain)", 16, "jpg",
             "Satellite/aerial imagery: best for spotting a landed rocket."),
    Provider("usgs_imagery_topo",
             "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryTopo/MapServer/tile/{z}/{y}/{x}",
             "USGS The National Map: Imagery + Topo (public domain)", 16, "jpg",
             "Imagery with roads, names and contours: best for driving to recovery."),
    Provider("usgs_topo",
             "https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}",
             "USGS The National Map: Topo (public domain)", 16, "png",
             "Topographic map (light background)."),
    Provider("usgs_shaded_relief",
             "https://basemap.nationalmap.gov/arcgis/rest/services/USGSShadedReliefOnly/MapServer/tile/{z}/{y}/{x}",
             "USGS The National Map: Shaded Relief (public domain)", 13, "png",
             "Terrain shading only (small download)."),
)}


# ---------------------------------------------------------------- MBTiles
class TileStore:
    """MBTiles file. Thread-safe (one connection, serialized by a lock; reads are µs).

    MBTiles rows use the TMS y axis (flipped); this API always takes XYZ ``y``.
    """

    def __init__(self, path: str | Path, create: bool = False):
        self.path = Path(path)
        if not create and not self.path.is_file():
            raise FileNotFoundError(f"no map file at {self.path} (run: uv run helios-maps fetch)")
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._lock = threading.Lock()
        if create:
            with self._lock:
                self._db.executescript("""
                    CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT);
                    CREATE TABLE IF NOT EXISTS tiles (zoom_level INTEGER, tile_column INTEGER,
                        tile_row INTEGER, tile_data BLOB,
                        PRIMARY KEY (zoom_level, tile_column, tile_row));
                """)
                self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def get(self, z: int, x: int, y: int) -> bytes | None:
        with self._lock:
            row = self._db.execute(
                "SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                (z, x, (1 << z) - 1 - y)).fetchone()
        return row[0] if row else None

    def has(self, z: int, x: int, y: int) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=?",
                (z, x, (1 << z) - 1 - y)).fetchone() is not None

    def put_many(self, tiles: list[tuple[int, int, int, bytes]]) -> None:
        with self._lock:
            self._db.executemany(
                "INSERT OR REPLACE INTO tiles VALUES (?, ?, ?, ?)",
                [(z, x, (1 << z) - 1 - y, data) for z, x, y, data in tiles])
            self._db.commit()

    def put(self, z: int, x: int, y: int, data: bytes) -> None:
        self.put_many([(z, x, y, data)])

    def metadata(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT name, value FROM metadata").fetchall())

    def set_metadata(self, **kv: object) -> None:
        with self._lock:
            self._db.executemany("INSERT OR REPLACE INTO metadata VALUES (?, ?)",
                                 [(k, str(v)) for k, v in kv.items()])
            self._db.commit()

    def stats(self) -> dict[int, tuple[int, int]]:
        """zoom -> (tile count, bytes)."""
        with self._lock:
            rows = self._db.execute("SELECT zoom_level, COUNT(*), SUM(LENGTH(tile_data)) FROM tiles "
                                    "GROUP BY zoom_level ORDER BY zoom_level").fetchall()
        return {z: (n, b or 0) for z, n, b in rows}

    def zoom_range(self) -> tuple[int, int] | None:
        s = self.stats()
        return (min(s), max(s)) if s else None


# ------------------------------------------------------------- planning
@dataclass(frozen=True)
class Ring:
    """Download zooms ``z_min..z_max`` within ``radius_km`` of the center."""

    z_min: int
    z_max: int
    radius_km: float


#: Friends of Amateur Rocketry (pad), see sim.flight.FAR_SITE.
FAR_CENTER = (-117.807167, 35.353333)

#: Default plan for an ~80,000 ft flight: wide context, then more detail toward
#: the pad (drift under drogue from 80 kft can be 10-30 km in strong winds).
DEFAULT_RINGS: tuple[Ring, ...] = (
    Ring(5, 9, 250.0),    # regional context (Mojave, Edwards, Ridgecrest, Bakersfield)
    Ring(10, 12, 80.0),   # whole recovery area incl. worst-case drift from 80 kft
    Ring(13, 13, 60.0),   # ~20 m/pixel
    Ring(14, 14, 40.0),   # ~10 m/pixel: dirt roads visible
    Ring(15, 15, 25.0),   # ~5 m/pixel
    Ring(16, 16, 10.0),   # ~2 m/pixel around the pad and likely landing zones
)

PRESETS: dict[str, tuple[tuple[float, float], tuple[Ring, ...]]] = {
    "far": (FAR_CENTER, DEFAULT_RINGS),
    "far-small": (FAR_CENTER, (Ring(5, 10, 100.0), Ring(11, 13, 25.0), Ring(14, 15, 8.0))),
    "far-xl": (FAR_CENTER, DEFAULT_RINGS + (Ring(17, 17, 3.0),)),
}


def plan_tiles(center: tuple[float, float], rings: tuple[Ring, ...] | list[Ring],
               max_zoom: int = 22) -> Iterator[tuple[int, int, int]]:
    """Every (z, x, y) needed for ``rings`` around ``center`` (lon, lat), no duplicates."""
    lon, lat = center
    seen: set[tuple[int, int, int]] = set()
    for ring in rings:
        r_m = ring.radius_km * 1000
        for z in range(ring.z_min, min(ring.z_max, max_zoom) + 1):
            x0, y0 = lonlat_to_tile(*offset_lonlat(lon, lat, -r_m, r_m), z)
            x1, y1 = lonlat_to_tile(*offset_lonlat(lon, lat, r_m, -r_m), z)
            cx, cy = lonlat_to_world(lon, lat, z)
            r_px = r_m / meters_per_pixel(lat, z)
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    # Keep tiles whose nearest point is within the circle.
                    nx = min(max(cx, x * TILE_SIZE), (x + 1) * TILE_SIZE)
                    ny = min(max(cy, y * TILE_SIZE), (y + 1) * TILE_SIZE)
                    if (nx - cx) ** 2 + (ny - cy) ** 2 <= r_px ** 2 and (z, x, y) not in seen:
                        seen.add((z, x, y))
                        yield z, x, y


# --------------------------------------------------------------- fetching
@dataclass
class FetchResult:
    planned: int = 0
    skipped: int = 0  # already in the store
    downloaded: int = 0
    missing: int = 0  # 404 / empty from the server (no coverage)
    failed: int = 0
    bytes: int = 0


def http_get(url: str, timeout: float = 20.0) -> bytes | None:
    """GET with our User-Agent. ``None`` on 404 (no tile there)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https/http URLs
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def fetch_tiles(store: TileStore, url_template: str, tiles: list[tuple[int, int, int]],
                workers: int = 4, max_rps: float = 20.0, retries: int = 3,
                progress: Callable[[FetchResult], None] | None = None,
                getter: Callable[[str], bytes | None] = http_get,
                stop: threading.Event | None = None) -> FetchResult:
    """Download ``tiles`` into ``store``; resumable (existing tiles are skipped)."""
    res = FetchResult(planned=len(tiles))
    todo = [t for t in tiles if not store.has(*t)]
    res.skipped = len(tiles) - len(todo)
    lock = threading.Lock()
    min_gap = 1.0 / max_rps if max_rps > 0 else 0.0
    next_slot = [time.monotonic()]
    batch: list[tuple[int, int, int, bytes]] = []

    def one(t: tuple[int, int, int]) -> None:
        z, x, y = t
        url = url_template.format(z=z, x=x, y=y)
        for attempt in range(retries + 1):
            if stop is not None and stop.is_set():
                return
            with lock:  # global politeness: at most max_rps requests per second
                slot = max(next_slot[0], time.monotonic())
                next_slot[0] = slot + min_gap
            delay = slot - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            try:
                data = getter(url)
            except Exception:  # noqa: BLE001 - network errors: retry with backoff
                if attempt == retries:
                    with lock:
                        res.failed += 1
                    return
                time.sleep(0.5 * 2 ** attempt)
                continue
            with lock:
                if not data:
                    res.missing += 1
                else:
                    res.downloaded += 1
                    res.bytes += len(data)
                    batch.append((z, x, y, data))
                    if len(batch) >= 200:
                        store.put_many(batch)
                        batch.clear()
            return

    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(one, t) for t in todo]
        for i, f in enumerate(cf.as_completed(futs)):
            f.result()
            if progress and (i % 50 == 0 or i == len(futs) - 1):
                progress(res)
    with lock:
        if batch:
            store.put_many(batch)
    return res
