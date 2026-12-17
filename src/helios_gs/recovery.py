"""Recovery helpers: where is it, which way, how far, and files for phones.

Pure functions (no Qt), used by the Recovery panel and its tests:

* coordinate formats a recovery team reads over the radio or types into a
  phone: decimal degrees, degrees + decimal minutes (most handheld GPS), DMS;
* great-circle distance and initial bearing, with compass words;
* GPX and KML waypoint files (open in Google Earth, Gaia, OnX, Avenza, any
  handheld GPS) so the team can navigate to the stages without signal.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from xml.sax.saxutils import escape

EARTH_R = 6_371_008.8
COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
           "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


@dataclass
class Waypoint:
    name: str
    lat: float
    lon: float
    alt_m: float | None = None
    t_wall: float | None = None
    note: str = ""


def distance_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """(metres, initial bearing deg from true north) from point 1 to point 2."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    d = 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return d, math.degrees(math.atan2(y, x)) % 360


def compass(bearing: float) -> str:
    return COMPASS[round((bearing % 360) / 22.5) % 16]


def fmt_distance(m: float, units: str = "imperial") -> str:
    if units == "metric":
        return f"{m:.0f} m" if m < 1000 else f"{m / 1000:.2f} km"
    ft = m / 0.3048
    return f"{ft:.0f} ft" if ft < 1500 else f"{m / 1609.344:.2f} mi"


def fmt_coord(lat: float, lon: float, style: str = "dd") -> str:
    """``dd`` 35.34712, -117.80921 · ``ddm`` N35° 20.827' W117° 48.553' · ``dms`` N35° 20' 49.6\" ..."""
    if style == "dd":
        return f"{lat:.5f}, {lon:.5f}"

    def part(v: float, pos: str, neg: str) -> str:
        h = pos if v >= 0 else neg
        v = abs(v)
        d = int(v)
        m = (v - d) * 60
        if style == "ddm":
            if round(m, 3) >= 60:
                d, m = d + 1, 0.0
            return f"{h}{d}° {m:06.3f}'"
        mi = int(m)
        s = (m - mi) * 60
        if round(s, 1) >= 60:
            mi, s = mi + 1, 0.0
        if mi >= 60:
            d, mi = d + 1, 0
        return f"{h}{d}° {mi:02d}' {s:04.1f}\""

    return f"{part(lat, 'N', 'S')} {part(lon, 'E', 'W')}"


def _iso(t: float | None) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def gpx(waypoints: Iterable[Waypoint], creator: str = "Helios Ground Station") -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<gpx version="1.1" creator="{escape(creator)}" xmlns="http://www.topografix.com/GPX/1/1">']
    for w in waypoints:
        out.append(f'  <wpt lat="{w.lat:.7f}" lon="{w.lon:.7f}">')
        if w.alt_m is not None:
            out.append(f"    <ele>{w.alt_m:.1f}</ele>")
        if w.t_wall:
            out.append(f"    <time>{_iso(w.t_wall)}</time>")
        out.append(f"    <name>{escape(w.name)}</name>")
        if w.note:
            out.append(f"    <desc>{escape(w.note)}</desc>")
        out.append("  </wpt>")
    out.append("</gpx>")
    return "\n".join(out) + "\n"


def kml(waypoints: Iterable[Waypoint], name: str = "Recovery") -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           f"  <name>{escape(name)}</name>"]
    for w in waypoints:
        out.append(f"  <Placemark><name>{escape(w.name)}</name>"
                   + (f"<description>{escape(w.note)}</description>" if w.note else "")
                   + f"<Point><coordinates>{w.lon:.7f},{w.lat:.7f},{(w.alt_m or 0):.1f}</coordinates>"
                   "</Point></Placemark>")
    out.append("</Document></kml>")
    return "\n".join(out) + "\n"
