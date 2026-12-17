"""Simulated onboard rocket camera, so the livestream can be rehearsed end to end.

Renders what a camera on the airframe would see from the simulated flight
(:mod:`helios_gs.sim.flight`): position, altitude and attitude. Each pixel's
view ray is rotated into the world, intersected with a spherical Earth, and
coloured from the **real offline map imagery** (``maps/*.mbtiles``, if
present; procedural desert otherwise) with distance haze, or from a sky that
darkens with altitude, plus the sun. The fuselage and a fin are in frame like a
real rocket cam, the exhaust glows while the motor burns, and the ``analog``
look adds the noise/scanlines of a 5.8 GHz analog video link.

Vectorized numpy at a reduced internal resolution, then upscaled: ~4-8 ms per
frame, so two cameras at 30 fps are affordable in the simulator.

Device string (``type: video``)::

    device: "sim:rocket?stage=sustainer&view=down&look=digital&fov=100"

``view``: ``down`` (looking aft along the body, the classic shot), ``up``
(looking forward past the nose), ``side`` (looking out sideways: horizon).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import cv2
import numpy as np

from ..core.attitude import q_matrix
from . import flight as sim_flight

EARTH_R = 6_371_000.0
SUN_DIR = np.array([0.55, -0.35, 0.76])  # ENU: morning sun high in the south-east
SUN_DIR = SUN_DIR / np.linalg.norm(SUN_DIR)

#: Ground mosaic levels: (zoom, half-size in metres). Finest first.
MOSAIC_LEVELS = ((15, 2_500.0), (12, 25_000.0), (9, 160_000.0))


@dataclass
class Mosaic:
    img: np.ndarray  # H x W x 3 uint8 (BGR)
    mpp: float  # metres per pixel
    cx: float  # pixel of the pad (east = +x, north = -y)
    cy: float


def build_mosaics(store: Any, lat: float, lon: float,
                  levels: tuple[tuple[int, float], ...] = MOSAIC_LEVELS) -> list[Mosaic]:
    """Stitch map tiles around (lat, lon) into one image per level (finest first)."""
    from ..maps.tiles import TILE_SIZE, lonlat_to_world, meters_per_pixel

    out = []
    zr = store.zoom_range() if store is not None else None
    for z, half in levels:
        if zr is None:
            break
        z = min(z, zr[1])
        if z < zr[0]:
            continue
        mpp = meters_per_pixel(lat, z)
        wx, wy = lonlat_to_world(lon, lat, z)
        r_px = half / mpp
        tx0, ty0 = int((wx - r_px) // TILE_SIZE), int((wy - r_px) // TILE_SIZE)
        tx1, ty1 = int((wx + r_px) // TILE_SIZE), int((wy + r_px) // TILE_SIZE)
        w, h = (tx1 - tx0 + 1) * TILE_SIZE, (ty1 - ty0 + 1) * TILE_SIZE
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (95, 140, 170)  # desert-ish fill where tiles are missing
        found = 0
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                data = store.get(z, tx, ty)
                if not data:
                    continue
                tile = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if tile is None or tile.shape[:2] != (TILE_SIZE, TILE_SIZE):
                    continue
                y, x = (ty - ty0) * TILE_SIZE, (tx - tx0) * TILE_SIZE
                img[y:y + TILE_SIZE, x:x + TILE_SIZE] = tile
                found += 1
        if found:
            out.append(Mosaic(img, mpp, wx - tx0 * TILE_SIZE, wy - ty0 * TILE_SIZE))
    return out


def procedural_ground(size: int = 1024, seed: int = 7) -> Mosaic:
    """Desert-like texture (used without map files): mottled tan with dry washes."""
    rng = np.random.default_rng(seed)
    noise = np.zeros((size, size), np.float32)
    for octave, amp in ((8, 1.0), (32, 0.5), (128, 0.25), (512, 0.12)):
        small = rng.random((octave, octave)).astype(np.float32)
        noise += amp * cv2.resize(small, (size, size), interpolation=cv2.INTER_CUBIC)
    noise = (noise - noise.min()) / (np.ptp(noise) or 1)
    base = np.array([110, 150, 180], np.float32)  # BGR tan
    dark = np.array([70, 100, 125], np.float32)
    img = base * (1 - noise[..., None] * 0.6) + dark * (noise[..., None] * 0.6)
    yy = np.arange(size)[:, None]
    roads = (np.abs(np.sin(yy / 97.0)) < 0.01) | (np.abs(np.sin(np.arange(size)[None, :] / 131.0)) < 0.01)
    img[roads] = (150, 175, 195)
    return Mosaic(img.clip(0, 255).astype(np.uint8), 60.0, size / 2, size / 2)


def camera_rays(w: int, h: int, fov_deg: float) -> np.ndarray:
    """Unit view rays (h, w, 3) in camera axes: x right, y up, z forward."""
    f = (w / 2) / math.tan(math.radians(fov_deg) / 2)
    xs = (np.arange(w) - (w - 1) / 2) / f
    ys = ((h - 1) / 2 - np.arange(h)) / f
    x, y = np.meshgrid(xs, ys)
    d = np.stack([x, y, np.ones_like(x)], axis=-1).astype(np.float32)
    return d / np.linalg.norm(d, axis=-1, keepdims=True)


def camera_axes(forward: tuple[float, float, float], up: tuple[float, float, float]) -> np.ndarray:
    """Rows = camera x (right), y (up), z (forward) in body axes; right-handed (x = y × z)."""
    z = np.asarray(forward, float)
    z /= np.linalg.norm(z)
    y = np.asarray(up, float)
    y = y - z * (y @ z)
    y /= np.linalg.norm(y)
    return np.stack([np.cross(y, z), y, z])


_OUT = math.tan(math.radians(8.0))  # down/up cams lean 8° away from the airframe (+Y)

#: Body axes: +Z nose, +X fin 1, +Y the camera's side of the airframe.
VIEWS = {
    "down": camera_axes((0.0, _OUT, -1.0), (1.0, 0.0, 0.0)),  # aft, airframe on the left
    "up": camera_axes((0.0, _OUT, 1.0), (-1.0, 0.0, 0.0)),  # forward past the nose
    "side": camera_axes((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),  # out sideways, nose up
}


class World:
    """Sky, sun and a spherical Earth textured with the offline map imagery.

    Shared by the onboard cameras and the ground tracking camera
    (:mod:`helios_gs.sim.trackcam`).
    """

    def __init__(self, maps_dir: str | Path | None = "maps"):
        self.mosaics = self._load_ground(maps_dir)

    @staticmethod
    def _load_ground(maps_dir: str | Path | None) -> list[Mosaic]:
        mosaics: list[Mosaic] = []
        if maps_dir:
            from ..maps.tiles import TileStore

            files = sorted(Path(maps_dir).glob("*.mbtiles")) if Path(maps_dir).is_dir() else []
            files.sort(key=lambda p: ("imagery" not in p.name, "topo" in p.name))  # imagery first
            if files:
                store = TileStore(files[0])
                try:
                    lat = float(sim_flight.SETTINGS.get("lat0", sim_flight.FAR_SITE[0]))
                    lon = float(sim_flight.SETTINGS.get("lon0", sim_flight.FAR_SITE[1]))
                    mosaics = build_mosaics(store, lat, lon)
                finally:
                    store.close()
        return mosaics + [procedural_ground()]

    def sample_ground(self, e: np.ndarray, n: np.ndarray) -> np.ndarray:
        """Ground colour (BGR float) at pad-relative east/north metres."""
        out = np.empty((e.size, 3), np.float32)
        todo = np.ones(e.size, bool)
        for m in self.mosaics:  # finest first
            if not todo.any():
                break
            px = m.cx + e[todo] / m.mpp
            py = m.cy - n[todo] / m.mpp
            hh, ww = m.img.shape[:2]
            inside = (px >= 0) & (px < ww - 1) & (py >= 0) & (py < hh - 1)
            if m is self.mosaics[-1]:  # procedural: tile endlessly
                px, py = px % (ww - 1), py % (hh - 1)
                inside[:] = True
            idx = np.flatnonzero(todo)[inside]
            px_ = m.img[py[inside].astype(np.int32), px[inside].astype(np.int32)]
            valid = px_.astype(np.int16).sum(axis=1) > 24  # imagery "no data" is black: fall through
            out[idx[valid]] = px_[valid]
            todo[idx[valid]] = False
        return out

    def shade(self, d: np.ndarray, h: float, east: float, north: float) -> tuple[np.ndarray, np.ndarray]:
        """Colours (N, 3 BGR float) for unit ENU rays ``d`` from a point ``h`` m above the
        ground at pad-relative ``east``/``north``; also the horizon colour (for haze)."""
        pz = EARTH_R + h  # spherical Earth, centre at (0, 0, -R) below the camera
        b = pz * d[:, 2]
        c = pz * pz - EARTH_R * EARTH_R
        disc = b * b - c
        hit = (disc >= 0) & (-b - np.sqrt(np.maximum(disc, 0)) > 0)
        t = np.where(hit, -b - np.sqrt(np.maximum(disc, 0)), 0.0)
        col = np.empty((d.shape[0], 3), np.float32)
        # Sky: blue near the ground, deep blue/black at altitude; bright near the horizon.
        el = np.clip(d[:, 2], -1, 1)
        dark = min(1.0, h / 28_000.0) ** 0.8
        zenith = np.array([170, 95, 35], np.float32) * (1 - dark) + np.array([25, 8, 4], np.float32) * dark
        horizon = np.array([235, 215, 190], np.float32) * (1 - 0.5 * dark)
        k = np.clip(el, 0, 1)[:, None] ** (0.45 + 0.4 * dark)
        sky = horizon * (1 - k) + zenith * k
        sun = np.clip(d @ SUN_DIR.astype(np.float32), -1, 1)
        # Sun: a small saturated disc, a tight bloom and a faint wide halo.
        glow = (np.exp((sun - 1) * 4000) * 400 + np.exp((sun - 1) * 300) * 120
                + np.exp((sun - 1) * 8) * 35 * (1 - 0.5 * dark))[:, None]
        col[:] = sky + glow
        if hit.any():
            dh = d[hit]
            th = t[hit]
            hx, hy, hz = dh[:, 0] * th, dh[:, 1] * th, pz + dh[:, 2] * th
            g = self.sample_ground(EARTH_R * np.arctan2(hx, hz) + east,
                                   EARTH_R * np.arctan2(hy, hz) + north)
            light = 0.85 + 0.15 * float(SUN_DIR[2])
            haze_k = 1 - np.exp(-th / (45_000.0 + h * 2.0))
            col[hit] = g * light * (1 - haze_k[:, None]) + horizon * 0.95 * haze_k[:, None]
        return col, horizon


class RocketCam:
    """Renders onboard views of a simulated stage. ``frame()`` returns BGR uint8."""

    def __init__(self, stage: str = "sustainer", width: int = 640, height: int = 360,
                 view: str = "down", fov_deg: float = 100.0, look: str = "digital",
                 maps_dir: str | Path | None = "maps", scale: float = 0.5):
        self.stage, self.view, self.look = stage, view, look
        self.w, self.h = width, height
        self.iw, self.ih = max(64, int(width * scale)), max(36, int(height * scale))
        cam = VIEWS.get(view, VIEWS["down"])
        self.cam_to_body = cam.T.astype(np.float32)  # columns: camera axes in body
        self.rays = camera_rays(self.iw, self.ih, fov_deg).reshape(-1, 3)
        self.world = World(maps_dir)
        self.mosaics = self.world.mosaics
        self.overlay, self.alpha = self._airframe_overlay()
        self._rng = np.random.default_rng(1)
        self._noise = [self._rng.integers(-18, 18, (height, width, 1), dtype=np.int16) for _ in range(6)]
        self.n = 0
        self.render_ms = 0.0

    # ------------------------------------------------------------- airframe
    def _airframe_overlay(self) -> tuple[np.ndarray, np.ndarray]:
        """Fuselage edge and a fin in frame (BGR image + alpha), for the down/up views."""
        w, h = self.w, self.h
        img = np.zeros((h, w, 3), np.uint8)
        alpha = np.zeros((h, w), np.float32)
        if self.view not in ("down", "up"):
            return img, alpha
        # Fuselage: a shaded cylinder edge along the left of the frame, widening toward the bottom.
        pts = np.array([[0, 0], [int(w * 0.10), 0], [int(w * 0.20), h], [0, h]], np.int32)
        cv2.fillPoly(alpha_mask := np.zeros((h, w), np.uint8), [pts], 255)
        grad = np.linspace(1.0, 0.35, w, dtype=np.float32)[None, :, None]
        body = (np.array([215, 215, 220], np.float32) * grad).astype(np.uint8)
        img[:] = np.broadcast_to(body, (h, w, 3))
        alpha = alpha_mask.astype(np.float32) / 255
        if self.view == "down":  # a fin sticking out toward the camera at the bottom
            fin = np.array([[int(w * 0.16), int(h * 0.62)], [int(w * 0.42), int(h * 0.97)],
                            [int(w * 0.40), h], [int(w * 0.18), h]], np.int32)
            fm = np.zeros((h, w), np.uint8)
            cv2.fillPoly(fm, [fin], 255)
            yy = np.linspace(0.55, 1.0, h, dtype=np.float32)[:, None, None]
            fin_col = (np.array([95, 92, 100], np.float32) * yy).astype(np.uint8)
            fin_img = np.broadcast_to(fin_col, (h, w, 3))
            img[fm > 0] = fin_img[fm > 0]
            cv2.polylines(img, [fin[:2]], False, (170, 170, 178), 2, cv2.LINE_AA)  # lit leading edge
            alpha = np.maximum(alpha, fm.astype(np.float32) / 255)
        alpha = cv2.GaussianBlur(alpha, (5, 5), 0)  # soft (out-of-focus) edges
        return img, alpha[..., None]

    # ---------------------------------------------------------------- render
    def render(self, st: Any) -> np.ndarray:
        """Render one frame for flight state ``st`` (``sim.flight.FlightState``)."""
        t0 = time.perf_counter()
        r_world = q_matrix(st.q).astype(np.float32)  # body -> ENU
        m = r_world @ self.cam_to_body  # camera -> ENU
        d = self.rays @ m.T  # (N, 3) ENU
        h = max(1.0, float(st.alt_agl) + 1.6)  # camera height above the ground
        col, _ = self.world.shade(d, h, st.east_m, st.north_m)
        img = col.reshape(self.ih, self.iw, 3).clip(0, 255).astype(np.uint8)
        img = cv2.resize(img, (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        burning = getattr(st, "phase", "") == "boost" or getattr(st, "accel", 0) > 15
        if burning and self.view == "down":
            self._plume(img)
        if self.alpha.any():
            img = (img * (1 - self.alpha) + self.overlay * self.alpha).astype(np.uint8)
        if self.look == "analog":
            img = self._analog(img)
        else:
            self._vignette(img)
        self.n += 1
        self.render_ms = (time.perf_counter() - t0) * 1000
        return img

    def _plume(self, img: np.ndarray) -> None:
        h, w = img.shape[:2]
        cx, cy = int(w * 0.30), h
        flick = 0.85 + 0.15 * math.sin(self.n * 1.7) * math.sin(self.n * 0.61)
        glow = np.zeros((h, w), np.float32)
        cv2.circle(glow, (cx, cy), int(h * 0.42 * flick), 1.0, -1)
        glow = cv2.GaussianBlur(glow, (0, 0), h * 0.12)
        add = glow[..., None] * np.array([120, 200, 255], np.float32)
        img[:] = np.clip(img + add, 0, 255).astype(np.uint8)

    def _vignette(self, img: np.ndarray) -> None:
        if not hasattr(self, "_vig"):
            h, w = img.shape[:2]
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            r = np.hypot((xx - w / 2) / (w / 2), (yy - h / 2) / (h / 2))
            self._vig = (1 - 0.35 * np.clip(r - 0.55, 0, 1) ** 1.5)[..., None].astype(np.float32)
        img[:] = (img * self._vig).astype(np.uint8)

    def _analog(self, img: np.ndarray) -> np.ndarray:
        """5.8 GHz analog video: noise, softness, scanlines, colour bleed."""
        img = cv2.GaussianBlur(img, (3, 1), 0)
        noisy = img.astype(np.int16) + self._noise[self.n % len(self._noise)]
        noisy[::2] -= 14  # scanlines
        out = np.clip(noisy, 0, 255).astype(np.uint8)
        out[:, 2:, 2] = out[:, :-2, 2]  # red channel bleed
        return out


class RocketCamCapture:
    """``cv2.VideoCapture``-like wrapper the video plugin can open for ``sim:rocket``."""

    def __init__(self, spec: str, width: int, height: int, fps: float,
                 maps_dir: str | Path | None = "maps"):
        q = parse_qs(spec.partition("?")[2])
        get = lambda k, d: q.get(k, [d])[0]  # noqa: E731
        self.fps = fps
        self.stage = get("stage", "sustainer")
        self.cam = RocketCam(self.stage, width, height, view=get("view", "down"),
                             fov_deg=float(get("fov", "100")), look=get("look", "digital"),
                             maps_dir=get("maps", None) or maps_dir,
                             scale=float(get("scale", "0.5")))
        self._next = time.monotonic()

    def isOpened(self) -> bool:  # noqa: N802 - mimic cv2 API
        return True

    def read(self) -> tuple[bool, np.ndarray]:
        self._next += 1.0 / self.fps
        delay = self._next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -1.0:
            self._next = time.monotonic()  # fell far behind: don't try to catch up
        st = sim_flight.shared_profile(self.stage).now()
        return True, self.cam.render(st)

    def get(self, prop: int) -> float:
        return {cv2.CAP_PROP_FPS: self.fps, cv2.CAP_PROP_FRAME_WIDTH: self.cam.w,
                cv2.CAP_PROP_FRAME_HEIGHT: self.cam.h}.get(prop, 0.0)

    def set(self, prop: int, value: float) -> bool:
        return False

    def release(self) -> None:
        pass
