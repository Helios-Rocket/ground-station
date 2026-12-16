"""Deterministic two-stage flight profiles used by every simulator.

Not a real trajectory model; it only needs plausible, *consistent* numbers so
all simulated radios on one stage agree, the two stages visibly diverge after
separation, and auto-aim has something sensible to chase.

Timeline (seconds after liftoff, default parameters):

* 0–3      booster burn, both stages together
* 3        separation. The booster coasts (high drag) to a low apogee, then
           drogue/main and lands. The sustainer coasts ``stage2_delay_s``,
* 4–8      sustainer burn, then coast to a much higher apogee, drogue/main, land.

Each stage drifts in its own direction under canopy so their positions differ.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pymap3d

G = 9.80665
PHASES = ("pad", "boost", "coast", "drogue", "main", "landed")


@dataclass
class FlightState:
    t: float
    phase: str  # one of PHASES
    alt_agl: float
    vvel: float
    accel: float
    lat: float
    lon: float
    alt_msl: float
    hvel: float


@dataclass
class FlightProfile:
    """One vehicle's flight. ``stage="sustainer"`` adds the second burn after separation."""

    stage: str = "sustainer"
    lat0: float = 32.990254  # Spaceport America-ish
    lon0: float = -106.975359
    alt0: float = 1401.0
    pad_s: float = 10.0
    booster_burn_s: float = 3.0
    booster_accel: float = 100.0  # thrust/mass, m/s^2
    stage2_delay_s: float = 1.0
    stage2_burn_s: float = 4.0
    stage2_accel: float = 80.0
    stack_drag_k: float = 0.0004  # both stages together, before separation
    drag_k: float | None = None  # a_drag = -k v|v| after separation; default depends on stage
    main_alt: float = 300.0
    drogue_rate: float = 25.0
    main_rate: float = 6.0
    drift_e: float | None = None  # m/s under canopy; default depends on stage
    drift_n: float | None = None
    landed_s: float = 30.0  # stay landed this long before looping
    start: float | None = None  # monotonic start; None = now on first use

    def __post_init__(self) -> None:
        booster = self.stage == "booster"
        if self.drag_k is None:
            self.drag_k = 0.0012 if booster else 0.00025
        if self.drift_e is None:
            self.drift_e = -3.0 if booster else 6.0
        if self.drift_n is None:
            self.drift_n = 4.0 if booster else 2.0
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

    def _integrate(self, dt: float = 0.02) -> None:
        """Precompute height/velocity/accel/phase tables; queries interpolate."""
        burn_end = self.booster_burn_s + (0 if self.stage == "booster"
                                          else self.stage2_delay_s + self.stage2_burn_s)
        t, h, v = 0.0, 0.0, 0.0
        ts, hs, vs, as_, ph = [], [], [], [], []
        phase = "boost"
        while True:
            if phase in ("boost", "coast"):
                k = self.stack_drag_k if t < self.booster_burn_s else self.drag_k
                a = self._thrust(t) - G - k * v * abs(v)
                phase = "boost" if self._thrust(t) > 0 else "coast"
                if t > burn_end and v <= 0:
                    phase = "drogue"
                    self.t_apogee, self.apogee = t, h
            if phase == "drogue":
                a, v = 0.0, -self.drogue_rate
                if h <= self.main_alt:
                    phase = "main"
            if phase == "main":
                a, v = 0.0, -self.main_rate
            ts.append(t)
            hs.append(h)
            vs.append(v)
            as_.append(a)
            ph.append(PHASES.index(phase))
            if phase in ("boost", "coast"):
                v += a * dt
            h += v * dt
            t += dt
            if h <= 0 and t > burn_end:
                break
        self.t_landed = t
        self._t, self._h = np.array(ts), np.array(hs)
        self._v, self._a, self._ph = np.array(vs), np.array(as_), np.array(ph)

    # ----------------------------------------------------------------- queries
    def now(self) -> FlightState:
        if self.start is None:
            self.start = time.monotonic()
        return self.at((time.monotonic() - self.start) % self.period)

    def at(self, t_since_start: float) -> FlightState:
        t = t_since_start - self.pad_s
        if t < 0:
            phase, h, v, a = "pad", 0.0, 0.0, 0.0
        elif t >= self.t_landed:
            phase, h, v, a = "landed", 0.0, 0.0, 0.0
        else:
            i = int(np.searchsorted(self._t, t, side="right")) - 1
            phase = PHASES[int(self._ph[i])]
            h = float(np.interp(t, self._t, self._h))
            v = float(np.interp(t, self._t, self._v))
            a = float(self._a[i])
        # Horizontal: weathercock during ascent, then drift under canopy.
        tt = max(0.0, min(t, self.t_landed))
        t_up = min(tt, self.t_apogee)
        e = 15 * t_up + self.drift_e * max(0.0, tt - self.t_apogee)
        n = 3 * t_up + self.drift_n * max(0.0, tt - self.t_apogee)
        lat, lon, alt = pymap3d.enu2geodetic(e, n, h, self.lat0, self.lon0, self.alt0)
        hvel = 0.0 if phase in ("pad", "landed") else (
            15.0 if tt < self.t_apogee else float(np.hypot(self.drift_e, self.drift_n)))
        return FlightState(t_since_start, phase, max(h, 0.0), v, a, float(lat), float(lon),
                           float(alt), hvel)


_shared: dict[str, FlightProfile] = {}
_override: FlightProfile | None = None
_start: float | None = None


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
        _shared[stage] = FlightProfile(stage=stage, start=_start)
    return _shared[stage]


def reset_shared_profile(profile: FlightProfile | None = None) -> None:
    """Tests: force every stage to ``profile`` (or clear back to defaults with ``None``)."""
    global _override, _start
    _override = profile
    _shared.clear()
    _start = None
