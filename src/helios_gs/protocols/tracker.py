"""Antenna tracker wire protocol (PLACEHOLDER until the tracker firmware is defined).

The tracker plugin only talks to a :class:`TrackerCodec`, so replacing this
protocol means writing a new codec subclass and selecting it with
``codec: my_module:MyCodec`` in the config. Nothing else changes.

Placeholder ASCII protocol, newline-terminated, case-insensitive:

=============================  ===============================================
Ground station -> tracker      Meaning
=============================  ===============================================
``ENABLE``                     Energise motors / accept pointing commands
``DISABLE``                    De-energise motors
``HOME``                       Run homing sequence
``RESET``                      Reboot / clear faults
``POINT <az> <el>``            Point to azimuth/elevation (degrees, 2 dp)
``STATUS``                     Request an immediate ``POS`` report
=============================  ===============================================

=============================  ===============================================
Tracker -> ground station      Meaning
=============================  ===============================================
``POS <az> <el> [<state>]``    Current pointing (periodic, e.g. 10 Hz)
``ACK <command>``              Command accepted
``ERR <text>``                 Command rejected / fault
=============================  ===============================================
"""

from __future__ import annotations

from typing import Any


class TrackerCodec:
    """Encodes commands and decodes tracker feedback lines. Subclass to change protocol."""

    line_based: bool = True

    def enable(self) -> bytes:
        return b"ENABLE\n"

    def disable(self) -> bytes:
        return b"DISABLE\n"

    def home(self) -> bytes:
        return b"HOME\n"

    def reset(self) -> bytes:
        return b"RESET\n"

    def status(self) -> bytes:
        return b"STATUS\n"

    def point(self, az: float, el: float) -> bytes:
        return f"POINT {az:.2f} {el:.2f}\n".encode()

    def decode(self, line: str) -> dict[str, Any] | None:
        """Decode one line from the tracker. ``None`` if unrecognised."""
        toks = line.strip().split()
        if not toks:
            return None
        kind = toks[0].upper()
        try:
            if kind == "POS" and len(toks) >= 3:
                out: dict[str, Any] = {"type": "pos", "az": float(toks[1]), "el": float(toks[2])}
                if len(toks) >= 4:
                    out["state"] = toks[3].lower()
                return out
        except ValueError:
            return {"type": "error", "text": f"malformed: {line.strip()}"}
        if kind == "ACK":
            return {"type": "ack", "command": " ".join(toks[1:]).upper()}
        if kind == "ERR":
            return {"type": "error", "text": " ".join(toks[1:])}
        return None


def normalize_az(az: float) -> float:
    """Wrap azimuth into [0, 360)."""
    az = az % 360.0
    return 0.0 if az == 360.0 else az


def clamp_el(el: float, lo: float = 0.0, hi: float = 90.0) -> float:
    return max(lo, min(hi, el))
