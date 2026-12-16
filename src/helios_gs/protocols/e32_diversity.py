"""Teensy 3.2 dual-E32 LoRa diversity receiver: control/status port (USB serial #2).

The receiver enumerates as **two** USB serial ports (Teensyduino "Dual Serial"):

* **Port 1, data:** the packets as received over the air (the selected radio's
  copy immediately, the other radio's copy after a 40 ms window if the selected
  one missed it). The payload is whatever the vehicle transmits (APro for
  WINTER), so it is handled by that protocol's plugin, not here.
* **Port 2, control:** human-readable status lines about twice a second, and
  newline-terminated text commands.

E32 modules cannot report RSSI over UART, so each radio's **link quality**
``q`` is a running percentage of packets it caught out of all packets either
radio heard.

Status line (from the firmware description)::

    ms=12345 mode=AUTO sel=A | A q=98.5% rx=120 miss=2 last=350ms | B q=91.0% rx=114 miss=8 last=350ms

A radio whose startup configuration read-back failed is flagged ``(cfg!)``.

Commands: ``A`` / ``B`` force a radio, ``AUTO`` automatic selection (switches
when the other radio is 10 points better), ``?`` immediate status line,
``RESET`` clears statistics, ``CFG`` re-prints the startup configuration
result.

The exact output text was described, not specified byte-for-byte, so the
parser is deliberately tolerant: ``key=value`` tokens in any order, unknown
keys kept, units (``%``, ``ms``) stripped, and any line that is not a status
line is returned as a ``message`` (boot banner, CFG report, errors).
"""

from __future__ import annotations

import re
from typing import Any

RADIOS = ("A", "B")
_KV = re.compile(r"([A-Za-z_]+)=(\S+)")
_NUM = re.compile(r"^-?\d+(?:\.\d+)?")


def _value(raw: str) -> Any:
    """``'98.5%'`` -> 98.5, ``'350ms'`` -> 350, ``'AUTO'`` -> ``'AUTO'``."""
    m = _NUM.match(raw)
    if m and raw[m.end():] in ("", "%", "ms", "s"):
        txt = m.group(0)
        return float(txt) if "." in txt else int(txt)
    return raw


def parse_line(line: str) -> dict[str, Any] | None:
    """Parse one control-port line. ``None`` for blank lines."""
    line = line.strip()
    if not line:
        return None
    sections = [s.strip() for s in line.split("|")]
    head = dict(_KV.findall(sections[0]))
    if "mode" not in head or "sel" not in head:
        return {"type": "message", "text": line,
                "cfg_error": "cfg!" in line or "FAIL" in line.upper()}

    out: dict[str, Any] = {
        "type": "status",
        "uptime_ms": _value(head["ms"]) if "ms" in head else None,
        "mode": head["mode"].upper(),
        "selected": head["sel"].upper(),
    }
    for sec in sections[1:]:
        if not sec:
            continue
        name = sec.split()[0].upper()
        if name not in RADIOS:
            continue
        r: dict[str, Any] = {k: _value(v) for k, v in _KV.findall(sec)}
        r["cfg_error"] = "cfg!" in sec
        # Normalised field names (keep originals too, for forward compatibility).
        if "q" in r:
            r["quality_pct"] = r["q"]
        if "last" in r and isinstance(r["last"], int | float):
            r["last_ms"] = r["last"]
        out[f"radio_{name.lower()}"] = r
    return out


# --------------------------------------------------------------------- commands
COMMANDS = {
    "select_a": "A",
    "select_b": "B",
    "auto": "AUTO",
    "status": "?",
    "reset": "RESET",
    "config": "CFG",
}


def encode_command(name: str, eol: str = "\n") -> bytes:
    """Plugin command name (``select_a``, ``auto``, ...) -> bytes on the wire."""
    try:
        return (COMMANDS[name] + eol).encode("ascii")
    except KeyError:
        raise ValueError(f"unknown diversity command {name!r}; known: {sorted(COMMANDS)}") from None


def format_status(uptime_ms: int, mode: str, sel: str, radios: dict[str, dict[str, Any]]) -> str:
    """Build a status line in the firmware's format (simulator and tests)."""
    parts = [f"ms={uptime_ms} mode={mode} sel={sel}"]
    for name in RADIOS:
        r = radios[name]
        last = f"{r['last_ms']}ms" if r.get("last_ms") is not None else "never"
        flag = " (cfg!)" if r.get("cfg_error") else ""
        parts.append(f"{name} q={r['q']:.1f}% rx={r['rx']} miss={r['miss']} last={last}{flag}")
    return " | ".join(parts)
