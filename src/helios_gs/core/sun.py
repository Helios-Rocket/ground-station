"""Where the sun is: azimuth/elevation for a place and time.

A compact solar-position formula (the US Naval Observatory's low-precision
one), good to about 0.1 degree from 1950 to 2050, which is plenty for "don't
point the tracking camera at the sun" and "the spotters will lose it in the
glare". No refraction correction.
"""

from __future__ import annotations

import math


def sun_az_el(lat: float, lon: float, t_unix: float) -> tuple[float, float]:
    """Sun (azimuth deg from true north, clockwise; elevation deg) seen from lat/lon at ``t_unix``."""
    d = t_unix / 86400.0 + 2440587.5 - 2451545.0  # days since J2000.0
    g = math.radians((357.529 + 0.98560028 * d) % 360)  # mean anomaly
    q = (280.459 + 0.98564736 * d) % 360  # mean longitude
    lam = math.radians(q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))  # ecliptic longitude
    eps = math.radians(23.439 - 0.00000036 * d)
    ra = math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam))
    dec = math.asin(math.sin(eps) * math.sin(lam))
    gmst = (18.697374558 + 24.06570982441908 * d) % 24
    ha = math.radians(gmst * 15 + lon) - ra
    phi = math.radians(lat)
    el = math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(ha))
    az = math.atan2(-math.sin(ha), math.tan(dec) * math.cos(phi) - math.sin(phi) * math.cos(ha))
    return math.degrees(az) % 360, math.degrees(el)


def angle_between(az1: float, el1: float, az2: float, el2: float) -> float:
    """Great-circle angle (deg) between two sky directions."""
    a1, e1, a2, e2 = map(math.radians, (az1, el1, az2, el2))
    c = math.sin(e1) * math.sin(e2) + math.cos(e1) * math.cos(e2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))
