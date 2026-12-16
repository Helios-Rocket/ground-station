"""Display units (``ui_settings.units``). All data stays SI; this only formats."""

from __future__ import annotations

FT = 0.3048
MI = 1609.344
MPH = 0.44704


def alt(m: float | None, units: str = "imperial", short: bool = False) -> str:
    if m is None:
        return "—"
    if units == "metric":
        return f"{m / 1000:,.2f} km" if abs(m) >= 10_000 and short else f"{m:,.0f} m"
    ft = m / FT
    return f"{ft / 1000:,.1f} kft" if abs(ft) >= 10_000 and short else f"{ft:,.0f} ft"


def speed(mps: float | None, units: str = "imperial") -> str:
    if mps is None:
        return "—"
    return f"{mps * 3.6:,.0f} km/h" if units == "metric" else f"{mps / MPH:,.0f} mph"


def vspeed(mps: float | None, units: str = "imperial") -> str:
    if mps is None:
        return "—"
    return f"{mps:+,.0f} m/s" if units == "metric" else f"{mps / FT:+,.0f} ft/s"


def dist(m: float | None, units: str = "imperial") -> str:
    if m is None:
        return "—"
    if units == "metric":
        return f"{m / 1000:,.2f} km" if m >= 1000 else f"{m:,.0f} m"
    return f"{m / MI:,.2f} mi" if m >= 0.25 * MI else f"{m / FT:,.0f} ft"


def accel(mps2: float | None, units: str = "imperial") -> str:
    return "—" if mps2 is None else f"{mps2 / 9.80665:+.1f} g"


def alt_value(m: float, units: str) -> float:
    """Number in display units (ft or m), for gauges and axes."""
    return m if units == "metric" else m / FT


def speed_value(mps: float, units: str) -> float:
    return mps * 3.6 if units == "metric" else mps / MPH


ALT_UNIT = {"metric": "m", "imperial": "ft"}
SPEED_UNIT = {"metric": "km/h", "imperial": "mph"}
