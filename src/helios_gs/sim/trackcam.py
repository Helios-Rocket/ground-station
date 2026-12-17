"""Simulated ground tracking camera: a long lens on the ground following a stage.

The camera stands at the ground station (or anywhere near the pad) and follows
one stage (normally the sustainer) through the whole flight:

* **Aim:** like a camera operator, it leads the target slightly and follows
  with lag, so the rocket wanders in the frame at liftoff. With
  ``aim=tracker:<name>`` it instead points wherever that antenna tracker
  points (a camera bolted to the tracker), so it shows the tracker's real
  pointing error.
* **Zoom:** ``zoom=auto`` keeps the rocket at about ``fill`` of the frame
  height, between ``fov_max`` (wide) and ``fov_min`` (full zoom). It widens
  quickly when the target moves fast or the aim lags, and zooms back in slowly.
  A number fixes the horizontal field of view in degrees.
* **Scene:** the same sky, sun and map-imagery Earth as the onboard cameras
  (:class:`helios_gs.sim.rocketcam.World`), the launch rail, both stages (one
  stack until separation), motor flames with glow, smoke trails that spread
  and drift with the wind, and parachutes.

Device string (``type: video``)::

    device: "sim:tracking?stage=sustainer&zoom=auto&aim=smooth"

Other parameters: ``lat``/``lon`` or ``east``/``north`` (camera position;
default the station location), ``height`` (lens height, m), ``fov_min``,
``fov_max``, ``fill``, ``osd=1`` (reticle and range/zoom readout), ``scale``.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import cv2
import numpy as np

from ..core.attitude import from_tilt, q_matrix
from . import flight as sim_flight
from .rocketcam import World, camera_axes, camera_rays

#: Airframe lengths (m) and diameter, for apparent size.
LENGTH = {"sustainer": 2.6, "booster": 2.0, "stack": 4.6}
DIAMETER = 0.10
BODY = np.array([236, 238, 240], np.float32)  # BGR, sunlit white airframe
FLAME = np.array([170, 235, 255], np.float32)
SMOKE = np.array([226, 230, 234], np.float32)
#: Default camera spot when the station location is unknown: 360 m SSE of the pad.
DEFAULT_POS = (200.0, -300.0)


def _wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def direction(az: float, el: float) -> np.ndarray:
    """Unit ENU vector for compass azimuth / elevation in degrees."""
    a, e = math.radians(az), math.radians(el)
    return np.array([math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)])


def az_el(v: np.ndarray) -> tuple[float, float]:
    return (math.degrees(math.atan2(v[0], v[1])) % 360.0,
            math.degrees(math.atan2(v[2], math.hypot(v[0], v[1]))))


class TrackCam:
    """Renders the tracking camera. ``render(profiles, t)`` returns BGR uint8."""

    def __init__(self, target: str = "sustainer", width: int = 640, height: int = 360,
                 east: float = DEFAULT_POS[0], north: float = DEFAULT_POS[1], lens_m: float = 1.6,
                 zoom: str | float = "auto", fov_min: float = 0.3, fov_max: float = 40.0,
                 fill: float = 0.3, osd: bool = False, maps_dir: str | Path | None = "maps",
                 scale: float = 0.5, world: World | None = None):
        self.target, self.w, self.h = target, width, height
        self.iw, self.ih = max(64, int(width * scale)), max(36, int(height * scale))
        self.pos = np.array([east, north, lens_m], float)
        self.zoom = zoom
        self.fov_min, self.fov_max, self.fill = fov_min, fov_max, fill
        self.fov = fov_max if zoom == "auto" else float(zoom)
        self.osd = osd
        self.world = world or World(maps_dir)
        self.az: float | None = None
        self.el = 0.0
        self.err_deg = 0.0  # angle between the aim and the target
        self._t_last: float | None = None
        self._trails: dict[int, list[tuple[np.ndarray, np.ndarray, np.ndarray]]] = {}
        self.n = 0
        self.render_ms = 0.0

    # -------------------------------------------------------------- scene
    def _objects(self, profiles: dict[str, Any], t: float) -> list[dict[str, Any]]:
        """Visible vehicles: one stack before separation, then both stages."""
        sus = profiles.get("sustainer") or next(iter(profiles.values()))
        st = sus.at(t)
        out = []
        if st.t_flight < sus.t_separation:
            out.append({"name": "stack", "st": st, "prof": sus, "len": LENGTH["stack"]})
        else:
            for name, p in profiles.items():
                out.append({"name": name, "st": p.at(t), "prof": p, "len": LENGTH.get(name, 2.0)})
        for o in out:
            s = o["st"]
            o["base"] = np.array([s.east_m, s.north_m, s.alt_agl])
            o["axis"] = q_matrix(s.q)[:, 2]  # body +Z (nose) in ENU
            o["burning"] = s.phase not in ("pad", "landed") and o["prof"]._thrust(s.t_flight) > 0
        return out

    def _trail_points(self, prof: Any) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """Exhaust points of every burn of ``prof`` (cached: the profile is deterministic):
        (tail positions ENU, seconds after liftoff, wind at that height)."""
        key = id(prof)
        if key not in self._trails:
            burns = [(0.0, prof.booster_burn_s)]
            if getattr(prof, "t_ignition2", None) is not None:
                burns.append((prof.t_ignition2, prof.t_burnout2))
            out = []
            for a, b in burns:
                tb = np.arange(a, b + 1e-6, 0.1)
                sts = [prof.at(prof.pad_s + x) for x in tb]
                pts = np.array([[s.east_m, s.north_m, s.alt_agl] for s in sts])
                wind = np.array([prof.wind(s.alt_agl) for s in sts])
                out.append((pts, tb, wind))
            self._trails[key] = out
        return self._trails[key]

    # ---------------------------------------------------------------- aim
    def _aim(self, objs: list[dict[str, Any]], dt: float, t: float,
             external: tuple[float, float] | None) -> np.ndarray:
        tgt = next((o for o in objs if o["name"] == self.target), objs[0])
        s = tgt["st"]
        centre = tgt["base"] + tgt["axis"] * tgt["len"] * 0.5
        rel = centre - self.pos
        rng = float(np.linalg.norm(rel))
        true_az, true_el = az_el(rel)
        if external is not None:  # camera on an antenna tracker
            self.az, self.el = external
        else:
            lead = rel + np.array([s.ve, s.vn, s.vvel]) * 0.12  # the operator leads a little
            daz, del_ = az_el(lead)
            if self.az is None or dt <= 0 or dt > 1.0:
                self.az, self.el = daz, del_
            else:
                k = 1 - math.exp(-dt / 0.15)
                step = 60.0 * dt  # pan/tilt head limit (deg/s)
                self.az = (self.az + max(-step, min(step, _wrap(daz - self.az) * k))) % 360.0
                self.el += max(-step, min(step, (del_ - self.el) * k))
            # Hand-held / wind shake, scaled to the zoom so it shows at any focal length.
            j = self.fov * 0.004
            self.az += j * (math.sin(t * 7.1) + 0.6 * math.sin(t * 13.3 + 1))
            self.el += j * (math.sin(t * 5.3 + 2) + 0.6 * math.sin(t * 11.9))
        fwd = direction(self.az, self.el)
        self.err_deg = math.degrees(math.acos(max(-1.0, min(1.0, float(fwd @ (rel / max(rng, 1e-6)))))))
        self.range_m, self.true_azel = rng, (true_az, true_el)
        # Zoom: rocket at `fill` of the frame height, but wide enough to contain the aim error.
        if self.zoom == "auto":
            v_fov = math.degrees(2 * math.atan(tgt["len"] / self.fill / 2 / max(rng, 1.0)))
            want = v_fov * self.w / self.h
            want = max(want, self.err_deg * 2.6)  # keep the target inside the middle ~40%
            want = min(self.fov_max, max(self.fov_min, want))
            tau = 0.25 if want > self.fov else 2.0  # zoom out fast, in slowly
            k = 1 - math.exp(-max(dt, 0.0) / tau) if dt > 0 else 1.0
            self.fov = math.exp(math.log(self.fov) + (math.log(want) - math.log(self.fov)) * k)
        return camera_axes(tuple(fwd), (0.0, 0.0, 1.0))

    # ------------------------------------------------------------- render
    def render(self, profiles: dict[str, Any], t: float, external: tuple[float, float] | None = None,
               ) -> np.ndarray:
        """Frame at ``t`` seconds since the profiles started (same clock as ``FlightProfile.at``)."""
        t0 = time.perf_counter()
        dt = 0.0 if self._t_last is None else t - self._t_last
        self._t_last = t
        objs = self._objects(profiles, t)
        axes = self._aim(objs, dt, t, external)  # rows: right, up, forward (ENU)
        rays = camera_rays(self.iw, self.ih, self.fov).reshape(-1, 3)
        d = rays @ axes
        col, _ = self.world.shade(d, float(self.pos[2]), float(self.pos[0]), float(self.pos[1]))
        img = col.reshape(self.ih, self.iw, 3).clip(0, 255).astype(np.uint8)
        img = cv2.resize(img, (self.w, self.h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
        f = (self.w / 2) / math.tan(math.radians(self.fov) / 2)

        def project(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
            c = (np.atleast_2d(p) - self.pos) @ axes.T
            z = c[:, 2]
            ok = z > 1.0
            zs = np.where(ok, z, 1.0)
            uv = np.stack([self.w / 2 + f * c[:, 0] / zs, self.h / 2 - f * c[:, 1] / zs], axis=1)
            return uv, np.where(ok, z, -1.0)

        self._draw_rail(img, objs, project, f)
        self._draw_smoke(img, objs, project, f)
        for o in objs:
            self._draw_vehicle(img, o, project, f)
        out = img.clip(0, 255).astype(np.uint8)
        if self.osd:
            self._draw_osd(out)
        self.n += 1
        self.render_ms = (time.perf_counter() - t0) * 1000
        return out

    def _draw_rail(self, img: np.ndarray, objs: list[dict[str, Any]], project: Any, f: float) -> None:
        prof = objs[0]["prof"]
        axis = q_matrix(from_tilt(prof.rail_tilt_deg, prof.launch_az_deg))[:, 2]
        uv, z = project(np.array([[0.0, 0.0, 0.0], axis * 6.0]))
        if (z > 0).all():
            th = max(1, int(round(0.08 * f / z[0])))
            cv2.line(img, tuple(map(int, uv[0])), tuple(map(int, uv[1])), (70, 72, 78), th, cv2.LINE_AA)

    def _draw_smoke(self, img: np.ndarray, objs: list[dict[str, Any]], project: Any, f: float) -> None:
        tf = objs[0]["st"].t_flight
        if tf <= 0:
            return
        profs = {id(o["prof"]): o["prof"] for o in objs}
        # Before separation both burns come from the stack: draw each burn once.
        alpha = np.zeros((self.h, self.w), np.float32)
        seen: set[tuple[float, float]] = set()
        for prof in profs.values():
            for pts, tb, wind in self._trail_points(prof):
                key = (round(float(tb[0]), 2), round(float(tb[-1]), 2))
                if key in seen:
                    continue
                seen.add(key)
                m = tb <= tf
                if m.sum() < 2:
                    continue
                age = tf - tb[m]
                p = pts[m].copy()
                p[:, :2] += wind[m] * age[:, None]
                p[:, 2] += 0.4 * age  # warm exhaust rises a little
                uv, z = project(p)
                width_m = np.minimum(1.2 + 1.4 * age, 60.0)
                a = 0.8 * np.exp(-age / 120.0)
                for i in range(len(p) - 1):
                    if z[i] <= 0 or z[i + 1] <= 0:
                        continue
                    px = width_m[i] * f / z[i]
                    th = int(max(1, min(80, px)))
                    val = float(a[i] * min(1.0, px))  # sub-pixel smoke is faint
                    p0, p1 = uv[i], uv[i + 1]
                    if not (np.isfinite(p0).all() and np.isfinite(p1).all()):
                        continue
                    if max(abs(p0[0]), abs(p0[1]), abs(p1[0]), abs(p1[1])) > 1e5:
                        continue
                    cv2.line(alpha, (int(p0[0]), int(p0[1])), (int(p1[0]), int(p1[1])), val, th,
                             cv2.LINE_AA)
        if alpha.any():
            alpha = cv2.GaussianBlur(alpha, (0, 0), 1.5)[..., None]
            img[:] = img * (1 - alpha) + SMOKE * alpha

    def _draw_vehicle(self, img: np.ndarray, o: dict[str, Any], project: Any, f: float) -> None:
        base, axis, length = o["base"], o["axis"], o["len"]
        uv, z = project(np.array([base, base + axis * length]))
        if (z <= 0).any() or not np.isfinite(uv).all() or np.abs(uv).max() > 1e5:
            return
        (x0, y0), (x1, y1) = uv
        th = DIAMETER * f / z[0]
        span = math.hypot(x1 - x0, y1 - y0)
        s = o["st"]
        if o["burning"]:
            tip = base - axis * length * (1.1 + 0.15 * math.sin(self.n * 1.9))
            fuv, fz = project(tip)
            if fz[0] > 0 and np.isfinite(fuv).all() and np.abs(fuv).max() < 1e5:
                cv2.line(img, (int(x0), int(y0)), (int(fuv[0][0]), int(fuv[0][1])),
                         tuple(float(c) for c in FLAME), max(1, int(th * 1.6)), cv2.LINE_AA)
            self._glow(img, x0, y0, min(40.0, max(2.5, th * 3.0)))
        if span < 2.5 and th < 1.5:  # too far to resolve: a sunlit glint
            cv2.circle(img, (int(x0), int(y0)), 2, tuple(float(c) for c in BODY), -1, cv2.LINE_AA)
        else:
            cv2.line(img, (int(x0), int(y0)), (int(x1), int(y1)), tuple(float(c) for c in BODY),
                     max(1, int(round(th))), cv2.LINE_AA)
        if s.phase in ("drogue", "main"):  # canopy above the airframe
            r_m = 0.35 if s.phase == "drogue" else 1.0
            top = base + np.array([0.0, 0.0, length + (2.5 if s.phase == "drogue" else 6.0)])
            cuv, cz = project(top)
            if cz[0] > 0 and np.isfinite(cuv).all() and np.abs(cuv).max() < 1e5:
                r = max(1, int(r_m * f / cz[0]))
                cx, cy = int(cuv[0][0]), int(cuv[0][1])
                cv2.ellipse(img, (cx, cy), (r, max(1, r // 2)), 0, 180, 360, (40, 60, 230), -1,
                            cv2.LINE_AA)
                if r > 3:
                    cv2.line(img, (cx - r, cy), (int(x1), int(y1)), (200, 200, 200), 1, cv2.LINE_AA)
                    cv2.line(img, (cx + r, cy), (int(x1), int(y1)), (200, 200, 200), 1, cv2.LINE_AA)

    def _glow(self, img: np.ndarray, x: float, y: float, r: float) -> None:
        """Additive flame glow (local, so its cost doesn't depend on the frame size)."""
        r = min(r, 200.0)
        x0, x1 = max(0, int(x - 3 * r)), min(self.w, int(x + 3 * r) + 1)
        y0, y1 = max(0, int(y - 3 * r)), min(self.h, int(y + 3 * r) + 1)
        if x0 >= x1 or y0 >= y1:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        g = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * r * r))[..., None]
        img[y0:y1, x0:x1] += g * FLAME * 1.1

    def _draw_osd(self, img: np.ndarray) -> None:
        w, h = self.w, self.h
        c = (235, 235, 235)
        cx, cy, g = w // 2, h // 2, max(8, h // 30)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            cv2.line(img, (cx + dx * g, cy + dy * g), (cx + dx * 3 * g, cy + dy * 3 * g), c, 1, cv2.LINE_AA)
        zoom = 40.0 / self.fov
        txt = (f"TRK {self.target.upper()}  RNG {self.range_m / 1000:5.2f} km  AZ {self.az:05.1f}"
               f"  EL {self.el:04.1f}  FOV {self.fov:4.1f}  x{zoom:.0f}")
        (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
        bar = img[h - 20 - th:h - 4, 4:16 + tw]
        bar[:] = (bar * 0.45).astype(np.uint8)
        cv2.putText(img, txt, (10, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.42, c, 1, cv2.LINE_AA)


class TrackCamCapture:
    """``cv2.VideoCapture``-like wrapper the video plugin opens for ``sim:tracking``.

    ``station``: (lat, lon) of the ground station (the default camera spot);
    ``tracker_aim``: callable returning the tracker's (az, el) or ``None``,
    used with ``aim=tracker:<name>``.
    """

    def __init__(self, spec: str, width: int, height: int, fps: float,
                 maps_dir: str | Path | None = "maps", station: tuple[float, float] | None = None,
                 tracker_aim: Any = None):
        q = parse_qs(spec.partition("?")[2])
        get = lambda k, d=None: q.get(k, [d])[0]  # noqa: E731
        self.fps = fps
        self.stage = get("stage", "sustainer")
        east, north = DEFAULT_POS
        lat, lon = get("lat"), get("lon")
        if lat is None and station is not None:
            lat, lon = station
        if lat is not None and lon is not None:
            import pymap3d

            lat0 = float(sim_flight.SETTINGS.get("lat0", sim_flight.FAR_SITE[0]))
            lon0 = float(sim_flight.SETTINGS.get("lon0", sim_flight.FAR_SITE[1]))
            east, north, _ = pymap3d.geodetic2enu(float(lat), float(lon), 0.0, lat0, lon0, 0.0)
        east = float(get("east", east))
        north = float(get("north", north))
        zoom = get("zoom", "auto")
        self.aim = get("aim", "smooth")
        self.tracker_aim = tracker_aim if self.aim.startswith("tracker") else None
        self.cam = TrackCam(self.stage, width, height, east=float(east), north=float(north),
                            lens_m=float(get("height", "1.6")),
                            zoom=zoom if zoom == "auto" else float(zoom),
                            fov_min=float(get("fov_min", "0.3")), fov_max=float(get("fov_max", "40")),
                            fill=float(get("fill", "0.3")), osd=get("osd", "0") in ("1", "true"),
                            maps_dir=get("maps") or maps_dir, scale=float(get("scale", "0.5")))
        self._next = time.monotonic()

    def isOpened(self) -> bool:  # noqa: N802 - mimic cv2 API
        return True

    def read(self) -> tuple[bool, np.ndarray]:
        self._next += 1.0 / self.fps
        delay = self._next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        elif delay < -1.0:
            self._next = time.monotonic()
        profiles = {s: sim_flight.shared_profile(s) for s in ("sustainer", "booster")}
        t = profiles[self.stage if self.stage in profiles else "sustainer"].now().t
        ext = None
        if self.tracker_aim is not None:
            try:
                ext = self.tracker_aim()
            except Exception:  # noqa: BLE001 - a missing tracker just means "aim yourself"
                ext = None
        return True, self.cam.render(profiles, t, external=ext)

    def get(self, prop: int) -> float:
        return {cv2.CAP_PROP_FPS: self.fps, cv2.CAP_PROP_FRAME_WIDTH: self.cam.w,
                cv2.CAP_PROP_FRAME_HEIGHT: self.cam.h}.get(prop, 0.0)

    def set(self, prop: int, value: float) -> bool:
        return False

    def release(self) -> None:
        pass
