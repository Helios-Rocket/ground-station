"""Tiny deterministic flight profile used by every simulator.

Not physics-accurate; it only needs plausible, *consistent* numbers so the
Featherweight, AltOS and APro simulators all describe the same rocket and the
auto-aim/tracker loop has something sensible to chase.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import pymap3d

G = 9.80665


@dataclass
class FlightState:
    t: float
    phase: str  # pad, boost, coast, drogue, main, landed
    alt_agl: float
    vvel: float
    accel: float
    lat: float
    lon: float
    alt_msl: float
    hvel: float


@dataclass
class FlightProfile:
    lat0: float = 32.990254  # Spaceport America-ish
    lon0: float = -106.975359
    alt0: float = 1401.0
    pad_s: float = 10.0
    burn_s: float = 4.0
    thrust_accel: float = 120.0  # m/s^2 net upward during burn
    main_alt: float = 300.0
    drogue_rate: float = 25.0
    main_rate: float = 6.0
    drift_e: float = 6.0  # m/s east under canopy / coast
    drift_n: float = 2.0
    landed_s: float = 30.0  # stay landed this long before looping
    start: float | None = None  # monotonic start; None = now on first use

    def __post_init__(self) -> None:
        b = self.burn_s
        self.v_burnout = self.thrust_accel * b
        self.h_burnout = 0.5 * self.thrust_accel * b * b
        self.t_apogee = b + self.v_burnout / G
        self.apogee = self.h_burnout + self.v_burnout**2 / (2 * G)
        self.t_main = self.t_apogee + (self.apogee - self.main_alt) / self.drogue_rate
        self.t_landed = self.t_main + self.main_alt / self.main_rate
        self.period = self.pad_s + self.t_landed + self.landed_s

    def now(self) -> FlightState:
        if self.start is None:
            self.start = time.monotonic()
        return self.at((time.monotonic() - self.start) % self.period)

    def at(self, t_since_start: float) -> FlightState:
        t = t_since_start - self.pad_s
        if t < 0:
            phase, h, v, a = "pad", 0.0, 0.0, 0.0
        elif t < self.burn_s:
            phase, a = "boost", self.thrust_accel
            v, h = a * t, 0.5 * a * t * t
        elif t < self.t_apogee:
            tc = t - self.burn_s
            phase, a = "coast", -G
            v = self.v_burnout - G * tc
            h = self.h_burnout + self.v_burnout * tc - 0.5 * G * tc * tc
        elif t < self.t_main:
            phase, a, v = "drogue", 0.0, -self.drogue_rate
            h = self.apogee - self.drogue_rate * (t - self.t_apogee)
        elif t < self.t_landed:
            phase, a, v = "main", 0.0, -self.main_rate
            h = self.main_alt - self.main_rate * (t - self.t_main)
        else:
            phase, h, v, a = "landed", 0.0, 0.0, 0.0
        # Horizontal: slight weathercock during ascent, then drift.
        tt = max(0.0, min(t, self.t_landed))
        e = self.drift_e * tt + 40 * math.sin(min(tt, self.t_apogee) / max(self.t_apogee, 1) * 1.2)
        n = self.drift_n * tt
        lat, lon, alt = pymap3d.enu2geodetic(e, n, h, self.lat0, self.lon0, self.alt0)
        hvel = math.hypot(self.drift_e, self.drift_n) if 0 <= t < self.t_landed else 0.0
        return FlightState(t_since_start, phase, max(h, 0.0), v, a, float(lat), float(lon),
                           float(alt), hvel)


_shared: FlightProfile | None = None


def shared_profile() -> FlightProfile:
    """The process-wide profile, so all simulated radios agree on one rocket."""
    global _shared
    if _shared is None:
        _shared = FlightProfile()
    return _shared


def reset_shared_profile(profile: FlightProfile | None = None) -> None:
    global _shared
    _shared = profile
