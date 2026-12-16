"""Offline slippy map widget (QPainter) for the ground station.

Fast by design: tiles are decoded on a worker thread into ``QImage`` and cached
as ``QPixmap`` (LRU); a missing tile is drawn from the nearest cached parent
(scaled) so panning/zooming never shows holes; overlays are plain QPainter
paths. Repaints only when the view or the data changes.
"""

from __future__ import annotations

import math
import queue
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from ...maps.tiles import TILE_SIZE, TileStore, lonlat_to_world, meters_per_pixel, world_to_lonlat
from .. import units as U


class TileLoader(QObject):
    """Decodes tiles from an MBTiles store on a background thread (newest request first)."""

    loaded = Signal(object, object)  # (z, x, y), QImage | None

    def __init__(self, store: TileStore | None):
        super().__init__()
        self.store = store
        self._q: queue.LifoQueue[tuple[int, int, int] | None] = queue.LifoQueue()
        self._pending: set[tuple[int, int, int]] = set()
        self._lock = threading.Lock()
        self._thr = threading.Thread(target=self._run, name="map-tiles", daemon=True)
        self._thr.start()

    def request(self, key: tuple[int, int, int]) -> None:
        with self._lock:
            if key in self._pending:
                return
            self._pending.add(key)
        self._q.put(key)

    def clear_pending(self) -> None:
        """Forget queued requests (e.g. after a big jump); in-flight ones still finish."""
        with self._lock:
            self._pending.clear()
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def stop(self) -> None:
        self._q.put(None)

    def _run(self) -> None:
        while True:
            key = self._q.get()
            if key is None:
                return
            with self._lock:
                if key not in self._pending:
                    continue
            img = None
            if self.store is not None:
                try:
                    data = self.store.get(*key)
                except Exception:  # noqa: BLE001 - a bad file must not kill the thread
                    data = None
                if data:
                    img = QImage.fromData(data)
                    if img.isNull():
                        img = None
            with self._lock:
                self._pending.discard(key)
            self.loaded.emit(key, img)


@dataclass
class Track:
    color: QColor
    label: str
    points: list[tuple[float, float, float]] = field(default_factory=list)  # lon, lat, alt
    last: dict[str, Any] | None = None
    last_t: float = 0.0


class MapView(QWidget):
    """Pan (drag), zoom (wheel, double-click), follow vehicles, show trails and markers."""

    MAX_CACHE = 600

    def __init__(self, store: TileStore | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(200, 150)
        self.setMouseTracking(True)
        self.store = store
        self.loader = TileLoader(store)
        self.loader.loaded.connect(self._on_tile)
        self.cache: OrderedDict[tuple[int, int, int], QPixmap] = OrderedDict()
        self.missing: set[tuple[int, int, int]] = set()
        zr = store.zoom_range() if store else None
        self.tile_zmin, self.tile_zmax = zr if zr else (0, 0)
        self.lon, self.lat, self.zoom = -117.807, 35.353, 12.0
        self.min_zoom, self.max_zoom = 3.0, 19.0
        self.tracks: dict[str, Track] = {}
        self.pad: dict[str, float] | None = None
        self.station: dict[str, float] | None = None
        self.trackers: dict[str, dict[str, Any]] = {}
        self.markers: list[tuple[float, float, str, QColor]] = []
        self.follow = "both"  # off | <vehicle> | both
        # Options (set by the panel).
        self.units = "imperial"
        self.dim = 0.25
        self.rings_km: list[float] = [1, 2, 5, 10, 20]
        self.show_rings = self.show_trails = self.show_trackers = self.show_landing = True
        self.show_labels = True
        self.trail_s = 0.0
        self.icon_px = 14
        self._drag: QPointF | None = None
        self._cursor: QPointF | None = None
        self.paint_ms = 0.0
        self._placed: list[QRectF] = []  # label rects drawn this frame
        self.attribution = (store.metadata().get("attribution", "") if store else "")

    # ------------------------------------------------------------ projection
    def world_center(self, z: float) -> tuple[float, float]:
        return lonlat_to_world(self.lon, self.lat, z)

    def to_screen(self, lon: float, lat: float) -> QPointF:
        cx, cy = self.world_center(self.zoom)
        x, y = lonlat_to_world(lon, lat, self.zoom)
        return QPointF(x - cx + self.width() / 2, y - cy + self.height() / 2)

    def to_lonlat(self, p: QPointF) -> tuple[float, float]:
        cx, cy = self.world_center(self.zoom)
        return world_to_lonlat(cx + p.x() - self.width() / 2, cy + p.y() - self.height() / 2, self.zoom)

    def set_view(self, lon: float, lat: float, zoom: float | None = None) -> None:
        self.lon, self.lat = lon, max(-85.0, min(85.0, lat))
        if zoom is not None:
            self.zoom = max(self.min_zoom, min(self.max_zoom, zoom))
        self.update()

    def fit(self, points: list[tuple[float, float]], margin_px: int = 60) -> None:
        """Center/zoom so every (lon, lat) is visible."""
        if not points:
            return
        if len(points) == 1:
            self.set_view(points[0][0], points[0][1], max(self.zoom, 13))
            return
        lons, lats = [p[0] for p in points], [p[1] for p in points]
        lo, hi = (min(lons), min(lats)), (max(lons), max(lats))
        w, h = max(50, self.width() - 2 * margin_px), max(50, self.height() - 2 * margin_px)
        x0, y0 = lonlat_to_world(lo[0], hi[1], 0)
        x1, y1 = lonlat_to_world(hi[0], lo[1], 0)
        span = max((x1 - x0) / w, (y1 - y0) / h, 1e-9)
        z = math.log2(1 / span)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        lon, lat = world_to_lonlat(cx, cy, 0)
        self.set_view(lon, lat, min(z, 16.5))

    # ----------------------------------------------------------------- data
    def update_vehicle(self, name: str, st: dict[str, Any], color: QColor, label: str) -> None:
        tr = self.tracks.get(name)
        if tr is None:
            tr = self.tracks[name] = Track(color, label)
        tr.color, tr.label = color, label
        lat, lon = st.get("lat"), st.get("lon")
        tr.last = st
        if lat is None or lon is None:
            return
        now = st.get("t", time.time())
        p = (lon, lat, st.get("alt_agl") or 0.0)
        if not tr.points or (now - tr.last_t >= 0.5 and (abs(tr.points[-1][0] - lon) > 2e-6
                                                         or abs(tr.points[-1][1] - lat) > 2e-6)):
            tr.points.append(p)
            tr.last_t = now
            if len(tr.points) > 20_000:
                del tr.points[: len(tr.points) - 20_000]

    def clear_trails(self) -> None:
        for tr in self.tracks.values():
            tr.points.clear()
        self.update()

    def follow_points(self) -> list[tuple[float, float]]:
        pts = []
        for name, tr in self.tracks.items():
            if self.follow in ("both", name) and tr.last and tr.last.get("lat") is not None:
                pts.append((tr.last["lon"], tr.last["lat"]))
        return pts

    def apply_follow(self) -> None:
        pts = self.follow_points()
        if self.follow == "off" or not pts:
            return
        if len(pts) == 1:
            self.set_view(pts[0][0], pts[0][1])
            return
        # Keep both stages (and the pad) in view.
        self.fit(pts + ([(self.pad["lon"], self.pad["lat"])] if self.pad else []), margin_px=80)

    # ---------------------------------------------------------------- tiles
    def _on_tile(self, key: tuple[int, int, int], img: QImage | None) -> None:
        if img is None:
            self.missing.add(key)
            return
        self.cache[key] = QPixmap.fromImage(img)
        self.cache.move_to_end(key)
        while len(self.cache) > self.MAX_CACHE:
            self.cache.popitem(last=False)
        self.update()

    def _tile(self, key: tuple[int, int, int]) -> QPixmap | None:
        pm = self.cache.get(key)
        if pm is not None:
            self.cache.move_to_end(key)
            return pm
        if key not in self.missing and self.store is not None:
            self.loader.request(key)
        return None

    def _draw_tiles(self, p: QPainter) -> None:
        if self.store is None or self.tile_zmax == 0:
            return
        tz = int(max(self.tile_zmin, min(self.tile_zmax, round(self.zoom))))
        scale = 2.0 ** (self.zoom - tz)
        cx, cy = self.world_center(tz)
        w, h = self.width(), self.height()
        left, top = cx - w / 2 / scale, cy - h / 2 / scale
        n = 2 ** tz
        x0, x1 = int(left // TILE_SIZE), int((left + w / scale) // TILE_SIZE)
        y0, y1 = max(0, int(top // TILE_SIZE)), min(n - 1, int((top + h / scale) // TILE_SIZE))
        size = TILE_SIZE * scale
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale != 1.0)
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                wx = tx % n
                dst = QRectF((tx * TILE_SIZE - left) * scale, (ty * TILE_SIZE - top) * scale,
                             size + 0.5, size + 0.5)
                pm = self._tile((tz, wx, ty))
                if pm is not None:
                    p.drawPixmap(dst, pm, QRectF(pm.rect()))
                    continue
                # Fall back to the nearest cached ancestor, scaled up.
                for up in range(1, 7):
                    pz = tz - up
                    if pz < self.tile_zmin:
                        break
                    pk = (pz, wx >> up, ty >> up)
                    ppm = self.cache.get(pk)
                    if ppm is None:
                        if up == 2 and pk not in self.missing:
                            self.loader.request(pk)
                        continue
                    frac = 1 << up
                    sub = ppm.width() / frac
                    src = QRectF((wx % frac) * sub, (ty % frac) * sub, sub, sub)
                    p.drawPixmap(dst, ppm, src)
                    break

    # ---------------------------------------------------------------- paint
    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        t0 = time.perf_counter()
        p = QPainter(self)
        self._placed: list[QRectF] = []
        p.fillRect(self.rect(), QColor("#10151c"))
        self._draw_tiles(p)
        if self.dim > 0:
            p.fillRect(self.rect(), QColor(8, 12, 18, int(255 * self.dim)))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._draw_grid_if_no_map(p)
        if self.show_rings and self.pad:
            self._draw_rings(p)
        if self.show_trackers:
            self._draw_trackers(p)
        self._draw_site_markers(p)
        for tr in self.tracks.values():
            self._draw_track(p, tr)
        self._draw_hud(p)
        p.end()
        self.paint_ms = (time.perf_counter() - t0) * 1000

    def _draw_grid_if_no_map(self, p: QPainter) -> None:
        if self.store is not None and self.cache:
            return
        p.setPen(QPen(QColor(255, 255, 255, 25), 1))
        mpp = meters_per_pixel(self.lat, self.zoom)
        step_deg = 10 ** math.floor(math.log10(max(1e-6, mpp * 120 / 111_320)))
        lon0, lat0 = self.to_lonlat(QPointF(0, self.height()))
        lon1, lat1 = self.to_lonlat(QPointF(self.width(), 0))
        k = math.floor(lon0 / step_deg)
        while k * step_deg <= lon1:
            x = self.to_screen(k * step_deg, self.lat).x()
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            k += 1
        k = math.floor(lat0 / step_deg)
        while k * step_deg <= lat1:
            y = self.to_screen(self.lon, k * step_deg).y()
            p.drawLine(QPointF(0, y), QPointF(self.width(), y))
            k += 1
        if self.store is None:
            p.setPen(QColor(255, 255, 255, 110))
            p.drawText(QRectF(0, 8, self.width(), 20), Qt.AlignmentFlag.AlignHCenter,
                       "No offline map: run  uv run helios-maps fetch")

    def _meters_to_px(self, m: float, lat: float) -> float:
        return m / meters_per_pixel(lat, self.zoom)

    def _draw_rings(self, p: QPainter) -> None:
        c = self.to_screen(self.pad["lon"], self.pad["lat"])
        font = QFont()
        font.setPointSize(8)
        p.setFont(font)
        for km in self.rings_km:
            r_m = km * (U.MI if self.units == "imperial" else 1000.0)
            r = self._meters_to_px(r_m, self.pad["lat"])
            if r < 12 or r > 6 * max(self.width(), self.height()):
                continue
            p.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, r, r)
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(QPointF(c.x() + r * 0.707 + 3, c.y() - r * 0.707 - 3),
                       f"{km:g} {'mi' if self.units == 'imperial' else 'km'}")

    def _draw_trackers(self, p: QPainter) -> None:
        loc0 = self.station
        for t in self.trackers.values():
            loc = t.get("location") or loc0
            if not loc or t.get("az") is None:
                continue
            c = self.to_screen(loc["lon"], loc["lat"])
            a = math.radians(t["az"])
            ln = max(self.width(), self.height()) * 1.5
            end = QPointF(c.x() + math.sin(a) * ln, c.y() - math.cos(a) * ln)
            col = QColor(t.get("color", "#ffffff"))
            col.setAlpha(140)
            p.setPen(QPen(col, 1.5, Qt.PenStyle.DashDotLine))
            p.drawLine(c, end)

    def _draw_site_markers(self, p: QPainter) -> None:
        if self.pad:
            c = self.to_screen(self.pad["lon"], self.pad["lat"])
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.setBrush(QColor("#e53935"))
            s = self.icon_px * 0.6
            p.drawPolygon(QPolygonF([QPointF(c.x(), c.y() - s), QPointF(c.x() + s, c.y() + s * 0.7),
                                     QPointF(c.x() - s, c.y() + s * 0.7)]))
            self._label(p, c + QPointF(s + 4, 4), "PAD", QColor("#ffffff"))
        if self.station:
            c = self.to_screen(self.station["lon"], self.station["lat"])
            p.setPen(QPen(QColor("#ffffff"), 2))
            p.setBrush(QColor("#26a69a"))
            s = self.icon_px * 0.45
            p.drawRect(QRectF(c.x() - s, c.y() - s, 2 * s, 2 * s))
            self._label(p, c + QPointF(s + 4, 4), "GS", QColor("#ffffff"))
        for lon, lat, text, col in self.markers:
            c = self.to_screen(lon, lat)
            p.setPen(QPen(col, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 5, 5)
            self._label(p, c + QPointF(8, -6), text, col)

    def _draw_track(self, p: QPainter, tr: Track) -> None:
        pts = tr.points
        if self.show_trails and len(pts) > 1:
            if self.trail_s > 0:
                keep = max(2, int(self.trail_s / 0.5))
                pts = pts[-keep:]
            path = QPainterPath()
            step = max(1, len(pts) // 4000)  # cap work for very long flights
            first = True
            for lon, lat, _ in pts[::step] + [pts[-1]]:
                sp = self.to_screen(lon, lat)
                if first:
                    path.moveTo(sp)
                    first = False
                else:
                    path.lineTo(sp)
            glow = QColor(tr.color)
            glow.setAlpha(70)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(glow, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
            p.setPen(QPen(tr.color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        st = tr.last
        if not st or st.get("lat") is None:
            return
        c = self.to_screen(st["lon"], st["lat"])
        if self.show_landing and st.get("landing_est"):
            le = st["landing_est"]
            lc = self.to_screen(le["lon"], le["lat"])
            col = QColor(tr.color)
            p.setPen(QPen(col, 1.5, Qt.PenStyle.DashLine))
            p.drawLine(c, lc)
            r = max(6.0, self._meters_to_px(le.get("radius_m", 100), le["lat"]))
            fill = QColor(tr.color)
            fill.setAlpha(40)
            p.setBrush(fill)
            p.drawEllipse(lc, r, r)
            p.setPen(QPen(col, 2.5))
            s = 6
            p.drawLine(lc + QPointF(-s, -s), lc + QPointF(s, s))
            p.drawLine(lc + QPointF(-s, s), lc + QPointF(s, -s))
            self._label(p, lc + QPointF(s + 4, s + 10), f"est. landing {le['t_s']:.0f} s", col)
        # Vehicle marker: arrow along the direction of travel (or attitude heading).
        hdg = None
        if st.get("ve") is not None and math.hypot(st["ve"], st["vn"]) > 1.0:
            hdg = math.degrees(math.atan2(st["ve"], st["vn"]))
        elif st.get("attitude"):
            hdg = st["attitude"].get("heading_deg")
        s = self.icon_px
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.setBrush(tr.color)
        if hdg is None:
            p.drawEllipse(c, s * 0.55, s * 0.55)
        else:
            a = math.radians(hdg)
            fwd = QPointF(math.sin(a), -math.cos(a))
            right = QPointF(math.cos(a), math.sin(a))
            p.drawPolygon(QPolygonF([c + fwd * s, c - fwd * (s * 0.6) + right * (s * 0.6),
                                     c - fwd * (s * 0.25), c - fwd * (s * 0.6) - right * (s * 0.6)]))
        if self.show_labels:
            alt = U.alt(st.get("alt_agl"), self.units, short=True)
            self._label(p, c + QPointF(s + 4, -4), f"{tr.label}  {alt}", tr.color, bold=True)

    def _label(self, p: QPainter, at: QPointF, text: str, color: QColor, bold: bool = False) -> None:
        f = QFont()
        f.setPointSize(9)
        f.setBold(bold)
        p.setFont(f)
        # Never overprint another label: move down a line until free (max 4 tries).
        fm = QFontMetricsF(f)
        r = QRectF(at.x(), at.y() - fm.ascent(), fm.horizontalAdvance(text), fm.height())
        for _ in range(4):
            if not any(r.intersects(o) for o in self._placed):
                break
            r.translate(0, fm.height())
        self._placed.append(r)
        at = QPointF(at.x(), r.y() + fm.ascent())
        p.setPen(QColor(0, 0, 0, 200))
        for dx, dy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            p.drawText(at + QPointF(dx, dy), text)
        p.setPen(color)
        p.drawText(at, text)

    def _draw_hud(self, p: QPainter) -> None:
        # Scale bar (bottom-left), attribution (bottom-right), cursor position (top-left).
        mpp = meters_per_pixel(self.lat, self.zoom)
        unit_m, unit = (U.MI, "mi") if self.units == "imperial" else (1000.0, "km")
        target = mpp * 120 / unit_m
        nice = 10 ** math.floor(math.log10(target))
        for k in (5, 2, 1):
            if k * nice <= target:
                nice *= k
                break
        px = nice * unit_m / mpp
        x, y = 12, self.height() - 14
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawLine(QPointF(x, y), QPointF(x + px, y))
        p.drawLine(QPointF(x, y - 5), QPointF(x, y))
        p.drawLine(QPointF(x + px, y - 5), QPointF(x + px, y))
        self._label(p, QPointF(x + px + 6, y + 4), f"{nice:g} {unit}", QColor("#ffffff"))
        if self.attribution:
            f = QFont()
            f.setPointSize(7)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 140))
            p.drawText(QRectF(0, self.height() - 16, self.width() - 6, 14),
                       Qt.AlignmentFlag.AlignRight, self.attribution)
        if self._cursor is not None:
            lon, lat = self.to_lonlat(self._cursor)
            text = f"{lat:.5f}, {lon:.5f}"
            if self.pad:
                from ...services.tracker import look_angles

                az, _, rng = look_angles({"lat": lat, "lon": lon, "alt_m": self.pad["alt_m"]}, self.pad)
                text += f"   {U.dist(rng, self.units)} @ {az:.0f}° from pad"
            self._label(p, QPointF(10, 18), text, QColor("#ffffff"))
        if self.follow != "off":
            self._label(p, QPointF(self.width() - 110, 18), f"FOLLOW {self.follow.upper()}",
                        QColor("#80cbc4"), bold=True)

    # ---------------------------------------------------------- interaction
    def wheelEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        steps = ev.angleDelta().y() / 120.0
        if not steps:
            return
        pos = ev.position()
        before = self.to_lonlat(pos)
        self.zoom = max(self.min_zoom, min(self.max_zoom, self.zoom + 0.25 * steps))
        after = self.to_lonlat(pos)
        self.set_view(self.lon + before[0] - after[0], self.lat + before[1] - after[1])

    def mousePressEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = ev.position()
            self.follow = "off"  # manual pan stops following

    def mouseMoveEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        self._cursor = ev.position()
        if self._drag is not None:
            cx, cy = self.world_center(self.zoom)
            d = ev.position() - self._drag
            self._drag = ev.position()
            self.lon, self.lat = world_to_lonlat(cx - d.x(), cy - d.y(), self.zoom)
        self.update()

    def mouseReleaseEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        self._drag = None

    def mouseDoubleClickEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        lon, lat = self.to_lonlat(ev.position())
        self.follow = "off"
        self.set_view(lon, lat, self.zoom + 1)

    def leaveEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        self._cursor = None
        self.update()


def find_maps(folder: str | Path) -> list[Path]:
    d = Path(folder)
    return sorted(d.glob("*.mbtiles")) if d.is_dir() else []


def open_store(path: str | Path | None) -> TileStore | None:
    try:
        return TileStore(path) if path else None
    except (FileNotFoundError, OSError):
        return None


