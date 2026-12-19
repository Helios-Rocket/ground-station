"""Flight state: per-vehicle sensor fusion, flight-event detection and the mission clock.

One ``flight_state`` plugin turns many raw sources into what every display
and the livestream actually need:

``vehicle.<sustainer|booster>`` (at ``rate_hz``)
    Best current estimate for the stage, merging every plugin tagged with that
    vehicle: ``alt_agl``, ``alt_msl``, ``vvel``, ``hvel``, ``speed``, ``accel``,
    ``mach``, ``q_pa`` (dynamic pressure), ``lat``/``lon``, ``range_m``/
    ``bearing_deg``/``elev_deg`` (from the ground station), ``downrange_m``
    (from the pad), maxima, ``phase``, ``attitude`` and ``events``.
    Each field comes from the highest-priority source whose value is fresher
    than ``max_age_s`` (else the freshest one; ``stale`` lists those fields).

``event.flight``
    One message per detected event: ``liftoff``, ``mach1``, ``max_q``,
    ``burnout``, ``separation``, ``ignition`` (2nd stage), ``apogee``,
    ``main``, ``landing``. Detection uses reported flight-computer phases when
    available and kinematics otherwise, so it works with any mix of radios.

``mission.<name>``
    The mission clock: ``t0`` (epoch seconds of T-0 or ``None``), ``mode``
    (``idle``/``countdown``/``hold``/``flight``), ``hold_left_s``, every
    event so far and the planned timeline (``plan`` option).

Commands: ``set_t0`` (``t`` epoch, or ``in_s`` seconds from now; default now),
``countdown`` (``seconds``), ``hold``, ``resume``, ``recycle`` (clear events,
maxima and T-0: e.g. after a scrub or between simulated flights).
"""

from __future__ import annotations

import math
import time
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from ..core import attitude
from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin

RHO0 = 1.225
SCALE_HEIGHT_M = 8500.0
#: Reported flight-computer states -> our phases.
PHASE_MAP = {"startup": "pad", "idle": "pad", "pad": "pad", "boost": "boost", "fast": "coast",
             "coast": "coast", "drogue": "drogue", "main": "main", "landed": "landed"}
APRO_PHASES = ("pad", "boost", "coast", "drogue", "main", "landed")
EVENT_ORDER = ("liftoff", "mach1", "max_q", "burnout", "separation", "ignition", "burnout2",
               "apogee", "main", "landing")
EVENT_LABELS = {"liftoff": "Liftoff", "mach1": "Mach 1", "max_q": "Max-Q", "burnout": "Burnout",
                "separation": "Stage separation", "ignition": "Stage 2 ignition",
                "burnout2": "Stage 2 burnout", "apogee": "Apogee", "main": "Main chute",
                "landing": "Landing"}


def enu_offset(origin: Any, lat: float, lon: float) -> tuple[float, float]:
    """(east, north) metres of lat/lon from ``origin`` (small-area approximation)."""
    return ((lon - origin.lon) * 111_320.0 * math.cos(math.radians(origin.lat)),
            (lat - origin.lat) * 111_320.0)


def enu_to_latlon(origin: Any, east: float, north: float) -> tuple[float, float]:
    return (origin.lat + north / 111_320.0,
            origin.lon + east / (111_320.0 * math.cos(math.radians(origin.lat))))


def speed_of_sound(alt_msl: float) -> float:
    t = 288.15 - 0.0065 * max(0.0, min(alt_msl, 11000.0))
    return math.sqrt(1.4 * 287.05 * t)


def air_density(alt_msl: float) -> float:
    return RHO0 * math.exp(-max(0.0, alt_msl) / SCALE_HEIGHT_M)


class PlanEvent(BaseModel):
    """A planned timeline entry (e.g. from your OpenRocket sim).

    ``t`` is the expected time; ``t_min``/``t_max`` (optional) the window it should fall in
    (shown as a band on the livestream timeline). Give a window alone and ``t`` is its middle.
    """

    event: str
    t: float | None = None  # seconds after T-0
    t_min: float | None = None
    t_max: float | None = None
    vehicle: str | None = None
    label: str | None = None

    @model_validator(mode="after")
    def _times(self) -> PlanEvent:
        if self.t is None:
            if self.t_min is None or self.t_max is None:
                raise ValueError(f"plan {self.event}: give t, or both t_min and t_max")
            self.t = (self.t_min + self.t_max) / 2
        if self.t_min is not None and self.t_max is not None and self.t_min > self.t_max:
            raise ValueError(f"plan {self.event}: t_min is after t_max")
        return self


class FlightStateOptions(BaseModel):
    rate_hz: float = 20.0
    vehicles: list[str] = ["sustainer", "booster"]
    #: Per-vehicle source priority (plugin names, best first). Default: every
    #: plugin with that ``vehicle:``, in config order.
    sources: dict[str, list[str]] = {}
    max_age_s: float = 3.0
    #: Ground elevation (m MSL) for converting GPS altitude to AGL. Default:
    #: ``station.location.alt_m``, else the first reported AGL/MSL pair.
    ground_alt_m: float | None = None
    liftoff_accel_mps2: float = 25.0
    liftoff_vvel_mps: float = 20.0
    liftoff_alt_m: float = 40.0
    #: Coasting = acceleration below this (gravity + drag pull it negative).
    burnout_accel_mps2: float = -2.0
    ignition_accel_mps2: float = 15.0
    separation_alt_m: float = 30.0
    apogee_drop_m: float = 20.0
    main_rate_mps: float = 12.0
    landing_alt_m: float = 60.0
    landing_still_s: float = 6.0
    #: ``auto``: the first liftoff sets T-0 (unless set manually first).
    t0_mode: Literal["auto", "manual"] = "auto"
    #: Re-arm automatically when every vehicle reports "pad" after landing
    #: (simulator loops; harmless with real hardware).
    auto_recycle: bool = True
    plan: list[PlanEvent] = []


class VehicleFusion:
    """Merges field candidates from several sources for one vehicle."""

    def __init__(self, vehicle: str, priority: list[str]):
        self.vehicle = vehicle
        self.priority = {n: i for i, n in enumerate(priority)}
        self.fields: dict[str, dict[str, tuple[Any, float]]] = {}
        self.attitude: tuple[dict[str, Any], float, str] | None = None

    def put(self, field: str, source: str, value: Any, t: float, rank_offset: int = 0) -> None:
        if value is None:
            return
        self.fields.setdefault(field, {})[f"{rank_offset:03d}|{source}"] = (value, t)

    def get(self, field: str, now: float, max_age: float) -> tuple[Any, float | None, bool]:
        """(value, age, fresh) of the best candidate."""
        cands = self.fields.get(field)
        if not cands:
            return None, None, False
        best = None
        for key, (v, t) in cands.items():
            off, _, src = key.partition("|")
            rank = (int(off), self.priority.get(src, 999))
            fresh = now - t <= max_age
            score = (0 if fresh else 1, rank if fresh else -t)
            if best is None or score < best[0]:
                best = (score, v, t, fresh)
        assert best is not None
        return best[1], now - best[2], best[3]


class VehicleTrack:
    """Event detection state for one vehicle."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.events: dict[str, float] = {}
        self.max_alt = self.max_speed = self.max_mach = self.max_q = 0.0
        self.max_alt_t = self.max_q_t = 0.0
        self.landed_since: float | None = None
        self.main_since: float | None = None
        self.coasting = False
        self.last_phase = "pad"


@register_plugin("flight_state")
class FlightStateService(Plugin):
    """Per-vehicle fused state, flight events and the mission clock."""

    Options = FlightStateOptions
    publishes = ("vehicle.<vehicle>", "event.flight", "mission.<name>")

    def on_start(self) -> None:
        app = self.ctx.app
        plugins = app.plugins if app else {}
        self.fusion: dict[str, VehicleFusion] = {}
        self.source_vehicle: dict[str, str] = {}
        for v in self.opts.vehicles:
            prio = self.opts.sources.get(v) or [n for n, p in plugins.items() if p.vehicle == v]
            self.fusion[v] = VehicleFusion(v, prio)
            for n in prio:
                self.source_vehicle[n] = v
        self.tracks = {v: VehicleTrack() for v in self.opts.vehicles}
        loc = getattr(self.ctx.station, "location", None)
        self.station = loc
        self.pad = getattr(self.ctx.station, "pad", None) or loc
        self.ground_alt = self.opts.ground_alt_m if self.opts.ground_alt_m is not None else (
            loc.alt_m if loc else None)
        self.t0: float | None = None
        self.mode = "idle"
        self.hold_left: float | None = None
        self.event_log: list[dict[str, Any]] = []
        self.latest: dict[str, dict[str, Any]] = {}
        self._track_prev: dict[str, tuple] = {}
        self.subscribe("telemetry.*", "position.*", "attitude.*", handler=self._on_msgs,
                       maxsize=50_000)
        self.accept_commands()
        self.set_state(State.WAITING, "no vehicle data yet")

    # ------------------------------------------------------------------- input
    def _on_msgs(self, msgs: list[Message]) -> None:
        for m in msgs:
            cat, _, rest = m.topic.partition(".")
            src, _, sub = rest.partition(".")
            veh = self.source_vehicle.get(src)
            if veh is None or sub == "gs":
                continue
            f, d, t = self.fusion[veh], m.data, m.t_wall
            if cat == "telemetry":
                if d.get("crc_ok") is False or "parse_error" in d:
                    continue
                f.put("alt_agl", src, d.get("height_m"), t)
                f.put("vvel", src, d.get("speed_mps"), t)
                f.put("accel", src, d.get("accel_mps2"), t)
                state = d.get("state")
                if isinstance(state, int) and 0 <= state < len(APRO_PHASES):
                    state = APRO_PHASES[state]
                if isinstance(state, str) and state in PHASE_MAP:
                    f.put("phase", src, PHASE_MAP[state], t)
            elif cat == "position":
                if d.get("lat") is None or d.get("lon") is None:
                    continue
                if d.get("fix", 3) is not None and d.get("fix", 3) < 2:
                    continue
                f.put("lat", src, d["lat"], t)
                f.put("lon", src, d["lon"], t)
                f.put("alt_msl", src, d.get("alt_m"), t)
                f.put("vvel", src, d.get("vvel_mps"), t, rank_offset=1)  # GPS: lower priority
                f.put("hvel", src, d.get("hvel_mps"), t)
                if self.ground_alt is None and d.get("alt_m") is not None:
                    agl, _, fresh = f.get("alt_agl", t, 1.0)
                    if fresh and agl is not None and agl < 20:
                        self.ground_alt = d["alt_m"] - agl
            elif cat == "attitude":
                f.attitude = (d, t, src)

    # --------------------------------------------------------------- commands
    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        now = time.time()
        if c == "set_t0":
            self.t0 = float(cmd["t"]) if cmd.get("t") is not None else now + float(cmd.get("in_s", 0))
            self.mode = "countdown" if self.t0 > now else "flight"
            self.hold_left = None
        elif c == "countdown":
            self.t0 = now + float(cmd["seconds"])
            self.mode, self.hold_left = "countdown", None
        elif c == "hold":
            if self.mode == "countdown" and self.t0 is not None:
                self.hold_left = max(0.0, self.t0 - now)
                self.mode = "hold"
        elif c == "resume":
            if self.mode == "hold" and self.hold_left is not None:
                self.t0 = now + self.hold_left
                self.mode, self.hold_left = "countdown", None
        elif c == "recycle":
            self.recycle()
        else:
            super().handle_command(cmd)
        self._publish_mission(now)

    def recycle(self) -> None:
        self.t0, self.mode, self.hold_left = None, "idle", None
        self.event_log.clear()
        for tr in self.tracks.values():
            tr.reset()

    # -------------------------------------------------------------------- loop
    def run(self) -> None:
        period = 1.0 / self.opts.rate_hz
        while not self.sleep(period):
            now = time.time()
            any_data = False
            for v in self.opts.vehicles:
                st = self._estimate(v, now)
                if st is None:
                    continue
                any_data = True
                self._detect(v, st, now)
                st["events"] = dict(self.tracks[v].events)
                self.latest[v] = st
                self.bus.publish(f"vehicle.{v}", st, source=self.name)
            if self.mode == "countdown" and self.t0 is not None and now >= self.t0:
                self.mode = "flight"
            self._publish_mission(now)
            if any_data:
                self.mark_data()
                self.set_state(State.OK, self._summary())

    def _summary(self) -> str:
        parts = []
        for v, st in self.latest.items():
            parts.append(f"{v} {st.get('phase')} {st.get('alt_agl') or 0:.0f} m")
        return "; ".join(parts)

    def _estimate(self, v: str, now: float) -> dict[str, Any] | None:
        f = self.fusion[v]
        if not f.fields and f.attitude is None:
            return None
        ma = self.opts.max_age_s
        st: dict[str, Any] = {"vehicle": v, "t": now}
        stale, ages = [], {}
        for k in ("alt_agl", "alt_msl", "vvel", "hvel", "accel", "lat", "lon", "phase"):
            val, age, fresh = f.get(k, now, ma)
            st[k] = val
            if age is not None:
                ages[k] = round(age, 2)
                if not fresh:
                    stale.append(k)
        self._velocity_from_track(v, st, now)
        g = self.ground_alt
        if st["alt_agl"] is None and st["alt_msl"] is not None and g is not None:
            st["alt_agl"] = st["alt_msl"] - g
        if st["alt_msl"] is None and st["alt_agl"] is not None and g is not None:
            st["alt_msl"] = st["alt_agl"] + g
        vv, hv = st["vvel"], st["hvel"]
        st["speed"] = math.hypot(vv or 0.0, hv or 0.0) if vv is not None or hv is not None else None
        alt_for_air = st["alt_msl"] if st["alt_msl"] is not None else (st["alt_agl"] or 0.0)
        if st["speed"] is not None:
            st["mach"] = st["speed"] / speed_of_sound(alt_for_air)
            st["q_pa"] = 0.5 * air_density(alt_for_air) * st["speed"] ** 2
        else:
            st["mach"] = st["q_pa"] = None
        if self.station and st["lat"] is not None and st["lon"] is not None:
            from ..services.tracker import look_angles

            s = self.station
            az, el, rng = look_angles(
                {"lat": st["lat"], "lon": st["lon"], "alt_m": st["alt_msl"] or s.alt_m},
                {"lat": s.lat, "lon": s.lon, "alt_m": s.alt_m})
            st.update(bearing_deg=az, elev_deg=el, range_m=rng)
        if self.pad and st["lat"] is not None and st["lon"] is not None:
            e, n = enu_offset(self.pad, st["lat"], st["lon"])
            st["downrange_m"] = math.hypot(e, n)
            vv = st["vvel"]
            if vv is not None and vv < -1.0 and st.get("ve") is not None and (st["alt_agl"] or 0) > 0:
                # Descending: where will it land if the drift stays as it is now?
                t_land = st["alt_agl"] / -vv
                le, ln = e + st["ve"] * t_land, n + st["vn"] * t_land
                lat, lon = enu_to_latlon(self.pad, le, ln)
                st["landing_est"] = {"lat": lat, "lon": lon, "t_s": t_land,
                                     "radius_m": 0.15 * math.hypot(st["ve"], st["vn"]) * t_land + 50}
        if f.attitude is not None and now - f.attitude[1] <= ma:
            a, t, src = f.attitude
            st["attitude"] = {**a, "age_s": round(now - t, 2), "from": src}
        elif (st.get("ve") is not None and (st["speed"] or 0) > 30 and (st["vvel"] or 0) > 0):
            # No (fresh) IMU attitude: while climbing fast, the nose points along the
            # velocity vector (zero angle of attack): a good estimate for a rocket.
            q = attitude.from_vector((st["ve"], st["vn"], st["vvel"]))
            st["attitude"] = attitude.attitude_message(q, "velocity", estimated=True)
        elif f.attitude is not None:
            a, t, src = f.attitude
            st["attitude"] = {**a, "age_s": round(now - t, 2), "from": src, "stale": True}
        tr = self.tracks[v]
        if st["alt_agl"] is not None and st["alt_agl"] > tr.max_alt:
            tr.max_alt, tr.max_alt_t = st["alt_agl"], now
        tr.max_speed = max(tr.max_speed, st["speed"] or 0.0)
        tr.max_mach = max(tr.max_mach, st["mach"] or 0.0)
        st.update(max_alt_agl=tr.max_alt, max_speed=tr.max_speed, max_mach=tr.max_mach,
                  stale=stale, ages=ages)
        return st

    def _velocity_from_track(self, v: str, st: dict[str, Any], now: float) -> None:
        """East/north velocity from successive fused GPS fixes (smoothed)."""
        lat, lon = st.get("lat"), st.get("lon")
        if lat is None or lon is None:
            return
        prev = self._track_prev.get(v)
        if prev is None or now - prev[2] > 10:
            self._track_prev[v] = (lat, lon, now, None, None)
            return
        dt = now - prev[2]
        if dt < 0.5:
            if prev[3] is not None:
                st["ve"], st["vn"] = prev[3], prev[4]
            return
        k = 111_320.0
        ve = (lon - prev[1]) * k * math.cos(math.radians(lat)) / dt
        vn = (lat - prev[0]) * k / dt
        if prev[3] is not None:  # light smoothing against GPS jitter
            ve, vn = 0.5 * ve + 0.5 * prev[3], 0.5 * vn + 0.5 * prev[4]
        self._track_prev[v] = (lat, lon, now, ve, vn)
        st["ve"], st["vn"] = ve, vn
        if st.get("hvel") is None:
            st["hvel"] = math.hypot(ve, vn)

    # ------------------------------------------------------------------ events
    def _event(self, v: str, name: str, t: float, st: dict[str, Any]) -> None:
        tr = self.tracks[v]
        if name in tr.events:
            return
        tr.events[name] = t
        if name == "liftoff" and self.opts.t0_mode == "auto" and self.mode != "flight":
            self.t0, self.mode, self.hold_left = t, "flight", None
        ev = {"vehicle": v, "event": name, "label": EVENT_LABELS.get(name, name), "t_wall": t,
              "t_plus": None if self.t0 is None else t - self.t0,
              "alt_agl": st.get("alt_agl"), "speed": st.get("speed")}
        self.event_log.append(ev)
        self.bus.publish("event.flight", ev, source=self.name)
        self.log.info("%s %s at T%+.1f s, %s m", v.upper(), ev["label"], ev["t_plus"] or 0.0,
                      f"{st.get('alt_agl') or 0:.0f}")

    def _detect(self, v: str, st: dict[str, Any], now: float) -> None:
        o, tr, ev = self.opts, self.tracks[v], self.tracks[v].events
        # Never detect events from stale data (a lost link must not "launch").
        fresh = {k: (None if k in st["stale"] else st[k]) for k in ("alt_agl", "vvel", "accel", "phase")}
        alt, vv, acc, phase = fresh["alt_agl"], fresh["vvel"], fresh["accel"], fresh["phase"]
        reported = phase
        if (o.auto_recycle and reported == "pad" and "landing" in ev
                and all("landing" in t.events or not t.events for t in self.tracks.values())):
            tr.reset()
            if all(not t.events for t in self.tracks.values()):
                self.recycle()
            return
        if "liftoff" not in ev:
            if (reported in ("boost", "coast") or (acc is not None and acc > o.liftoff_accel_mps2)
                    or (vv is not None and vv > o.liftoff_vvel_mps)
                    or (alt is not None and alt > o.liftoff_alt_m)):
                self._event(v, "liftoff", now, st)
            return
        if "apogee" not in ev:
            if (st["mach"] or 0) >= 1.0:
                self._event(v, "mach1", now, st)
            q = st["q_pa"] or 0.0
            if q > tr.max_q:
                tr.max_q, tr.max_q_t = q, now
            elif tr.max_q > 5000 and q < 0.9 * tr.max_q:
                self._event(v, "max_q", tr.max_q_t, st)
            if acc is not None:
                if acc < o.burnout_accel_mps2 and not tr.coasting:
                    tr.coasting = True
                    self._event(v, "burnout" if "burnout" not in ev else "burnout2", now, st)
                elif acc > o.ignition_accel_mps2 and tr.coasting and "ignition" not in ev:
                    tr.coasting = False
                    self._event(v, "ignition", now, st)
            elif reported == "coast" and "burnout" not in ev:
                self._event(v, "burnout", now, st)
            if (reported in ("drogue", "main", "landed")
                    or (alt is not None and tr.max_alt - alt > o.apogee_drop_m and (vv or 0) <= 0)):
                self._event(v, "apogee", tr.max_alt_t, st)
        self._check_separation(now)
        if "apogee" in ev and "main" not in ev:
            slow = vv is not None and -o.main_rate_mps < vv < 0 and (alt or 0) < 3000
            tr.main_since = (tr.main_since or now) if slow else None
            if reported == "main" or (tr.main_since and now - tr.main_since > 2.0):
                self._event(v, "main", now, st)
        if "apogee" in ev and "landing" not in ev:
            still = alt is not None and alt < o.landing_alt_m and abs(vv or 0) < 3
            tr.landed_since = (tr.landed_since or now) if still else None
            if reported == "landed" or (tr.landed_since and now - tr.landed_since >= o.landing_still_s):
                self._event(v, "landing", now, st)

    def _check_separation(self, now: float) -> None:
        if len(self.latest) < 2:
            return
        alts = [s.get("alt_agl") for s in self.latest.values()]
        if None in alts or any("separation" in t.events for t in self.tracks.values()):
            return
        if not all("liftoff" in t.events for t in self.tracks.values()):
            return
        if abs(alts[0] - alts[1]) > self.opts.separation_alt_m:
            for v, st in self.latest.items():
                self._event(v, "separation", now, st)

    # ----------------------------------------------------------------- mission
    def mission_state(self, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        return {"t0": self.t0, "mode": self.mode, "t": now,
                "t_plus": None if self.t0 is None else (
                    -self.hold_left if self.mode == "hold" else now - self.t0),
                "hold_left_s": self.hold_left, "events": list(self.event_log),
                "plan": [p.model_dump() for p in self.opts.plan],
                "vehicles": list(self.opts.vehicles)}

    def _publish_mission(self, now: float) -> None:
        self.publish("mission", self.mission_state(now))
