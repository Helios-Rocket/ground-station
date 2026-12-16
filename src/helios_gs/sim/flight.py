"""Deterministic two-stage flight profiles used by every simulator.

Not a precision trajectory tool, but physically shaped so every display
(plots, map, navball, 3D view, timeline, livestream) has realistic numbers:

* 2-D point-mass flight in the vertical plane of the launch azimuth:
  thrust along the nose, drag ``k·ρ(h)/ρ0·|v|·v`` with an exponential
  atmosphere, gravity. A small rail tilt produces a natural gravity turn.
* Two stages fly as one stack until booster burnout/separation; then the
  booster coasts (high drag) and the sustainer coasts ``stage2_delay_s``,
  ignites and burns ``stage2_burn_s``.
* Under drogue the descent rate scales with air density (fast up high), under
  main it is constant; both drift with a wind profile (with a jet stream).
* Attitude: nose along the velocity vector while flying, spin ("roll") from
  canted fins decaying after burnout, then swinging under the chutes.

Presets (``preset=``): ``"demo"`` (short, a few km: tests and quick demos)
and ``"far80k"`` (~80,000 ft sustainer apogee from Friends of Amateur Rocketry).
``time_scale`` speeds the whole flight up for demos (data rates unchanged).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, fields

import numpy as np
import pymap3d

from ..core.attitude import Quat, from_tilt

G = 9.80665
PHASES = ("pad", "boost", "coast", "drogue", "main", "landed")
SCALE_HEIGHT_M = 8500.0

#: Friends of Amateur Rocketry launch site (FAR licensing notice: 35°21'12"N
#: 117°48'25.8"W). Elevation ~620 m: verify on site (the GS GPS reports it).
FAR_SITE = (35.353333, -117.807167, 620.0)

PRESETS: dict[str, dict[str, float]] = {
    "demo": dict(pad_s=10.0, booster_burn_s=3.0, booster_accel=100.0, stage2_delay_s=1.0,
                 stage2_burn_s=4.0, stage2_accel=80.0, stack_drag_k=0.0004,
                 booster_drag_k=0.0012, sustainer_drag_k=0.00025, main_alt=300.0,
                 drogue_rate=25.0, main_rate=6.0, rail_tilt_deg=2.0, landed_s=30.0,
                 wind_mps=4.0, jet_mps=6.0, spin_dps=90.0),
    "far80k": dict(pad_s=20.0, booster_burn_s=4.5, booster_accel=110.0, stage2_delay_s=2.0,
                   stage2_burn_s=7.5, stage2_accel=95.0, stack_drag_k=0.00011,
                   booster_drag_k=0.0006, sustainer_drag_k=0.0001187, main_alt=460.0,
                   drogue_rate=30.0, main_rate=7.0, rail_tilt_deg=3.0, landed_s=60.0,
                   wind_mps=5.0, jet_mps=22.0, spin_dps=120.0),
}


@dataclass
class FlightState:
    t: float  # seconds since the profile (pad countdown) started
    phase: str  # one of PHASES
    alt_agl: float
    vvel: float
    accel: float
    lat: float
    lon: float
    alt_msl: float
    hvel: float
    t_flight: float = 0.0  # seconds since liftoff (negative on the pad)
    ve: float = 0.0  # east / north velocity (m/s)
    vn: float = 0.0
    q: Quat = (1.0, 0.0, 0.0, 0.0)  # attitude (see core.attitude)
    tilt: float = 0.0
    heading: float = 0.0
    roll: float = 0.0
    mach: float = 0.0
    east_m: float = 0.0  # position relative to the pad
    north_m: float = 0.0


def speed_of_sound(h: float) -> float:
    """Standard atmosphere (troposphere lapse, isothermal above 11 km)."""
    t = 288.15 - 0.0065 * min(h, 11000.0)
    return math.sqrt(1.4 * 287.05 * t)


@dataclass
class FlightProfile:
    """One vehicle's flight. ``stage="sustainer"`` adds the second burn after separation.

    Any parameter left ``None`` comes from the ``preset``.
    """

    stage: str = "sustainer"
    preset: str = "demo"
    lat0: float = FAR_SITE[0]
    lon0: float = FAR_SITE[1]
    alt0: float = FAR_SITE[2]
    launch_az_deg: float = 300.0  # rail leans into a westerly wind
    pad_s: float | None = None
    booster_burn_s: float | None = None
    booster_accel: float | None = None  # net thrust/mass, m/s^2
    stage2_delay_s: float | None = None
    stage2_burn_s: float | None = None
    stage2_accel: float | None = None
    stack_drag_k: float | None = None  # both stages together, before separation
    drag_k: float | None = None  # after separation; default per stage from the preset
    booster_drag_k: float | None = None
    sustainer_drag_k: float | None = None
    main_alt: float | None = None
    drogue_rate: float | None = None  # at sea-level density; faster up high
    main_rate: float | None = None
    rail_tilt_deg: float | None = None
    landed_s: float | None = None  # stay landed this long before looping
    wind_mps: float | None = None  # surface wind (blowing toward wind_to_deg)
    jet_mps: float | None = None  # extra wind around 11 km
    wind_to_deg: float = 75.0
    spin_dps: float | None = None
    time_scale: float = 1.0
    start: float | None = None  # monotonic start; None = now on first use

    def __post_init__(self) -> None:
        if self.preset not in PRESETS:
            raise ValueError(f"unknown flight preset {self.preset!r}; known: {sorted(PRESETS)}")
        for f in fields(self):
            if getattr(self, f.name) is None and f.name in PRESETS[self.preset]:
                setattr(self, f.name, PRESETS[self.preset][f.name])
        if self.drag_k is None:
            self.drag_k = self.booster_drag_k if self.stage == "booster" else self.sustainer_drag_k
        self._integrate()
        self.period = self.pad_s + self.t_landed + self.landed_s

    # ---------------------------------------------------------------- integrate
    def _thrust(self, t: float) -> float:
        if t < self.booster_burn_s:
            return self.booster_accel
        if self.stage != "booster":
            t2 = self.booster_burn_s + self.stage2_delay_s
            if t2 <= t < t2 + self.stage2_burn_s:
                return self.stage2_accel
        return 0.0

    def wind(self, h: float) -> tuple[float, float]:
        """Wind velocity (east, north) at height ``h`` AGL."""
        s = self.wind_mps * (1 + h / 3000.0) ** 0.3 + self.jet_mps * math.exp(-((h - 11000) / 4000) ** 2)
        a = math.radians(self.wind_to_deg)
        return s * math.sin(a), s * math.cos(a)

    def _integrate(self, dt: float = 0.02) -> None:
        """Precompute state tables; queries interpolate (fast, deterministic)."""
        burn_end = self.booster_burn_s + (0 if self.stage == "booster"
                                          else self.stage2_delay_s + self.stage2_burn_s)
        self.t_burnout1 = self.t_separation = self.booster_burn_s
        self.t_ignition2 = None if self.stage == "booster" else self.booster_burn_s + self.stage2_delay_s
        self.t_burnout2 = None if self.stage == "booster" else burn_end
        az = math.radians(self.launch_az_deg)
        ux, uy = math.sin(az), math.cos(az)  # unit downrange (east, north)
        rail = math.radians(self.rail_tilt_deg)
        t = x = h = 0.0
        vx = vh = 0.0
        de = dn = 0.0  # wind drift under canopy
        roll = 0.0
        rows = []
        phase = "boost"
        self.t_main = self.t_apogee = self.apogee = self.max_speed = 0.0
        self.max_mach = 0.0
        while True:
            thrust = self._thrust(t)
            rho = math.exp(-h / SCALE_HEIGHT_M)
            if phase in ("boost", "coast"):
                speed = math.hypot(vx, vh)
                k = self.stack_drag_k if t < self.booster_burn_s else self.drag_k
                if speed < 25.0:  # on/near the rail: thrust along the rail
                    dx, dh = math.sin(rail), math.cos(rail)
                else:
                    dx, dh = vx / speed, vh / speed
                drag = k * rho * speed
                ax = thrust * dx - drag * vx
                ah = thrust * dh - drag * vh - G
                if h <= 0 and ah < 0 and t < 0.1:
                    ah = 0.0
                phase = "boost" if thrust > 0 else "coast"
                if t > burn_end and vh <= 0:
                    phase = "drogue"
                    self.t_apogee, self.apogee = t, h
                tilt = math.degrees(math.atan2(abs(dx), dh)) if (dx or dh) else 0.0
                heading = self.launch_az_deg if dx >= 0 else (self.launch_az_deg + 180) % 360
                roll_rate = self.spin_dps if thrust > 0 else self.spin_dps * math.exp(
                    -(t - (self.t_burnout2 or self.t_burnout1)) / 6.0) if t > self.t_burnout1 else 0.0
                self.max_speed = max(self.max_speed, speed)
                self.max_mach = max(self.max_mach, speed / speed_of_sound(h))
            if phase in ("drogue", "main"):
                if phase == "drogue" and h <= self.main_alt:
                    phase = "main"
                    self.t_main = t
                rate = (self.drogue_rate / math.sqrt(rho)) if phase == "drogue" else self.main_rate
                we, wn = self.wind(h)
                vx, vh = 0.0, -rate
                ax = ah = 0.0
                de += we * dt
                dn += wn * dt
                swing = math.sin(1.3 * t) if phase == "drogue" else math.sin(0.8 * t)
                tilt = (160.0 + 15 * swing) if phase == "drogue" else (100.0 + 20 * swing)
                heading = (t * 20.0) % 360
                roll_rate = 25.0
            roll = (roll + roll_rate * dt + 180) % 360 - 180
            e = x * ux + de
            n = x * uy + dn
            ve = (vx * ux + (self.wind(h)[0] if phase in ("drogue", "main") else 0.0))
            vn = (vx * uy + (self.wind(h)[1] if phase in ("drogue", "main") else 0.0))
            rows.append((t, h, vh, ah, PHASES.index(phase), e, n, ve, vn, tilt, heading, roll,
                         math.hypot(vx, vh) / speed_of_sound(h)))
            if phase in ("boost", "coast"):
                vx += ax * dt
                vh += ah * dt
                x += vx * dt
            h += vh * dt
            t += dt
            if h <= 0 and t > burn_end:
                break
        self.t_landed = t
        tab = np.array(rows)
        (self._t, self._h, self._v, self._a, self._ph, self._e, self._n, self._ve, self._vn,
         self._tilt, self._hdg, self._roll, self._mach) = tab.T
        self.land_e, self.land_n = float(self._e[-1]), float(self._n[-1])

    # ----------------------------------------------------------------- queries
    def events(self) -> dict[str, float]:
        """Nominal event times (s after liftoff) for this stage: timeline 'plan'."""
        ev = {"liftoff": 0.0, "burnout": self.t_burnout1, "separation": self.t_separation}
        if self.stage != "booster":
            ev.update(ignition=self.t_ignition2, burnout2=self.t_burnout2)
        ev.update(apogee=self.t_apogee, main=self.t_main, landing=self.t_landed)
        return ev

    def now(self) -> FlightState:
        if self.start is None:
            self.start = time.monotonic()
        return self.at(((time.monotonic() - self.start) * self.time_scale) % self.period)

    def at(self, t_since_start: float) -> FlightState:
        t = t_since_start - self.pad_s
        if t < 0:
            phase, h, v, a = "pad", 0.0, 0.0, 0.0
            e = n = ve = vn = mach = 0.0
            tilt, heading, roll = self.rail_tilt_deg, self.launch_az_deg, 0.0
        elif t >= self.t_landed:
            phase, h, v, a = "landed", 0.0, 0.0, 0.0
            e, n, ve, vn, mach = self.land_e, self.land_n, 0.0, 0.0, 0.0
            tilt, heading, roll = 90.0, float(self._hdg[-1]), 0.0
        else:
            ts = self._t
            i = min(int(t / 0.02), len(ts) - 2)  # uniform grid: O(1) lookup
            f = (t - ts[i]) / (ts[i + 1] - ts[i])

            def lerp(arr: np.ndarray) -> float:
                return float(arr[i] + f * (arr[i + 1] - arr[i]))

            phase = PHASES[int(self._ph[i])]
            h, v, a = lerp(self._h), lerp(self._v), float(self._a[i])
            e, n, ve, vn = lerp(self._e), lerp(self._n), lerp(self._ve), lerp(self._vn)
            mach = lerp(self._mach)
            tilt, heading, roll = float(self._tilt[i]), float(self._hdg[i]), float(self._roll[i])
        lat, lon, alt = pymap3d.enu2geodetic(e, n, h, self.lat0, self.lon0, self.alt0)
        return FlightState(t_since_start, phase, max(h, 0.0), v, a, float(lat), float(lon),
                           float(alt), math.hypot(ve, vn), t_flight=t, ve=ve, vn=vn,
                           q=from_tilt(tilt, heading, roll), tilt=tilt, heading=heading,
                           roll=roll, mach=mach, east_m=e, north_m=n)


_shared: dict[str, FlightProfile] = {}
_override: FlightProfile | None = None
_start: float | None = None
#: Process-wide defaults for new shared profiles (config ``sim:``), see :func:`configure`.
SETTINGS: dict[str, float | str] = {}


def configure(**settings: float | str | None) -> None:
    """Set defaults (``preset``, ``time_scale``, ``lat0``/``lon0``/``alt0``,
    ``launch_az_deg``, ``pad_s``...) for every shared profile created after this."""
    SETTINGS.clear()
    SETTINGS.update({k: v for k, v in settings.items() if v is not None})
    _shared.clear()


def shared_profile(stage: str = "sustainer") -> FlightProfile:
    """The process-wide profile for ``stage``: all simulated radios on a stage agree.

    Both stages share one liftoff time, so they fly together until separation.
    """
    global _start
    if _override is not None:
        return _override
    if stage not in ("sustainer", "booster"):
        raise ValueError(f"unknown stage {stage!r} (sustainer or booster)")
    if stage not in _shared:
        if _start is None:
            _start = time.monotonic()
        # Build both stages together: they share liftoff and must loop with one
        # common period, or one would "relaunch" while the other is still flying.
        for st in ("sustainer", "booster"):
            _shared[st] = FlightProfile(stage=st, start=_start, **SETTINGS)  # type: ignore[arg-type]
        period = max(p.period for p in _shared.values())
        for p in _shared.values():
            p.period = period
    return _shared[stage]


def reset_shared_profile(profile: FlightProfile | None = None) -> None:
    """Tests: force every stage to ``profile`` (or clear back to defaults with ``None``)."""
    global _override, _start
    _override = profile
    _shared.clear()
    _start = None
