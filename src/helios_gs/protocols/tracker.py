"""Antenna tracker wire protocol: the one ``firmware/Antenna_Tracker`` speaks.

The tracker plugin only talks to a :class:`TrackerCodec`, so another tracker
with another protocol needs only a codec subclass, selected with
``codec: my_module:MyCodec`` in the config. Nothing else changes.

ASCII lines ended by ``\\n``, case-insensitive, 115200 baud. Angles in degrees:
azimuth clockwise from true north, elevation above the horizon.

=============================  ===============================================
Ground station -> tracker      Meaning
=============================  ===============================================
``HELLO``                      Reply ``ID HELIOS-TRACKER <fw> <proto> <name>``
``ENABLE`` / ``DISABLE``       Motors on / off (also clears a fault)
``POINT <az> <el>``            Go there (2 dp); confirmed by ``POS``, no ACK
``AXES <pan> <tilt>``          Move the axes themselves (axis degrees; testing)
``STOP``                       Stop where it is
``JOG <daz> <del>``            Move by that much
``HOME``                       Find home switches, go to the park position
``ZERO <az> <el>``             "It points at az/el now" (alignment)
``STATUS``                     Send ``POS`` now; also the link heartbeat
``SET <key> <value>``          Change a setting, reply ``CFG <key> <value>``
``GET <key>`` / ``CONFIG``     One setting / all, as ``CFG`` lines
``SAVE`` / ``DEFAULTS``        Keep settings in flash / factory settings
``RESET``                      Reboot
=============================  ===============================================

=====================================================  =======================
Tracker -> ground station                              Meaning
=====================================================  =======================
``POS <az> <el> [<state> [<target_az> <target_el>]]``  Pointing, ~10 Hz
``ACK <command>``                                      Accepted
``ERR <text>``                                         Rejected / fault
``ID HELIOS-TRACKER <fw> <proto> <name>``              Reply to HELLO, boot
``CFG <key> <value>``                                  A setting
``# <text>``                                           Comment / help
=====================================================  =======================

States: ``disabled idle moving homing nolink limit fault``. ``nolink``: nothing
heard from the ground station for ``link_timeout`` s, so it holds still.
"""

from __future__ import annotations

from typing import Any


class TrackerCodec:
    """Encodes commands and decodes tracker feedback lines. Subclass to change protocol."""

    line_based: bool = True

    def hello(self) -> bytes:
        return b"HELLO\n"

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

    def stop(self) -> bytes:
        return b"STOP\n"

    def point(self, az: float, el: float) -> bytes:
        return f"POINT {az:.2f} {el:.2f}\n".encode()

    def axes(self, pan: float, tilt: float) -> bytes:
        return f"AXES {pan:.2f} {tilt:.2f}\n".encode()

    def jog(self, daz: float, del_: float) -> bytes:
        return f"JOG {daz:.2f} {del_:.2f}\n".encode()

    def zero(self, az: float, el: float) -> bytes:
        return f"ZERO {az:.2f} {el:.2f}\n".encode()

    def set(self, key: str, value: Any) -> bytes:
        key, value = str(key).strip(), str(value).strip()
        if not key or any(c.isspace() for c in key) or not value or "\n" in value:
            raise ValueError(f"bad setting {key!r} = {value!r}")
        return f"SET {key} {value}\n".encode()

    def get(self, key: str) -> bytes:
        return f"GET {key.strip()}\n".encode()

    def config(self) -> bytes:
        return b"CONFIG\n"

    def save(self) -> bytes:
        return b"SAVE\n"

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
                if len(toks) >= 6:
                    out["device_target"] = [float(toks[4]), float(toks[5])]
                return out
        except ValueError:
            return {"type": "error", "text": f"malformed: {line.strip()}"}
        if kind == "ACK":
            return {"type": "ack", "command": " ".join(toks[1:]).upper()}
        if kind == "ERR":
            return {"type": "error", "text": " ".join(toks[1:])}
        if kind == "ID" and len(toks) >= 2:
            out = {"type": "id", "model": toks[1]}
            for key, tok in zip(("firmware", "protocol", "name"), toks[2:5], strict=False):
                out[key] = tok
            return out
        if kind == "CFG" and len(toks) >= 2:
            return {"type": "cfg", "key": toks[1].lower(), "value": " ".join(toks[2:])}
        if kind.startswith("#"):
            return {"type": "comment", "text": line.strip().lstrip("#").strip()}
        return None


def normalize_az(az: float) -> float:
    """Wrap azimuth into [0, 360)."""
    az = az % 360.0
    return 0.0 if az == 360.0 else az


def clamp_el(el: float, lo: float = -180.0, hi: float = 180.0) -> float:
    return max(lo, min(hi, el))
