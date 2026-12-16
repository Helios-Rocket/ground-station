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

Firmware: ``firmware/E32_Diversity_Receiver/E32_Diversity_Receiver.ino``
(``printStatus``, ``printConfig``, ``handleCommand``). Lines end ``\r\n``.

Status line, every 500 ms::

    ms=12345 mode=AUTO sel=A | A q=98.5% rx=120 miss=2 last=350ms | B(cfg!) q=0.0% rx=0 miss=7 last=-

``mode`` is ``AUTO`` or ``FORCED``. ``(cfg!)`` directly after the letter means
that radio's startup configuration read-back failed. ``last=-`` means the radio
has never received a packet. Quality starts at 0 % after boot / RESET.

Config report (at boot and on ``CFG``), one line per radio::

    CFG A OK 915MHz chan=53 sent: 00 00 3A 35 44  read: C0 00 00 3A 35 44
    CFG B FAIL 915MHz chan=15 sent: 00 00 3A 0F 44  read: (no reply)
    CFG B FAIL: 960 MHz is outside this module's range, not written

Command replies: ``OK forced A``, ``OK forced B``, ``OK auto``,
``OK stats cleared``, ``ERR commands: A, B, AUTO, ?, CFG, RESET``.

Commands (case-insensitive, ended by ``\r`` or ``\n``): ``A`` / ``B`` force a
radio, ``AUTO`` automatic selection (switches when the other radio is 10
points better), ``?`` (or ``STATUS``) immediate status line, ``RESET`` clears
statistics, ``CFG`` re-prints the configuration report.

The parser stays tolerant (``key=value`` in any order, unknown keys kept,
units stripped) so small firmware changes don't break the ground station;
anything unrecognised is returned as ``type: message``.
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


_SECTION = re.compile(r"^([AB])(\(cfg!\))?(?=\s|$)", re.IGNORECASE)
_CFG = re.compile(r"^CFG\s+([AB])\s+(OK|FAIL)\b:?\s*(.*)$", re.IGNORECASE)
_HEX = re.compile(r"\b[0-9A-Fa-f]{2}\b")


def _hex_list(text: str) -> list[int]:
    return [int(h, 16) for h in _HEX.findall(text)]


def _parse_config(m: re.Match[str], line: str) -> dict[str, Any]:
    radio, ok, rest = m.group(1).upper(), m.group(2).upper() == "OK", m.group(3)
    out: dict[str, Any] = {"type": "config", "radio": radio, "ok": ok, "cfg_error": not ok,
                           "text": line}
    f = re.search(r"(\d+)\s*MHz", rest)
    if f:
        out["freq_mhz"] = int(f.group(1))
    kv = dict(_KV.findall(rest))
    if "chan" in kv:
        out["chan"] = _value(kv["chan"])
    if "sent:" in rest:
        sent, _, read = rest.partition("sent:")[2].partition("read:")
        out["sent"] = _hex_list(sent)
        out["read"] = _hex_list(read)
        out["no_reply"] = "no reply" in read
    if "outside" in rest:
        out["reason"] = "frequency outside module range"
    return out


def parse_line(line: str) -> dict[str, Any] | None:
    """Parse one control-port line. ``None`` for blank lines."""
    line = line.strip()
    if not line:
        return None
    m = _CFG.match(line)
    if m:
        return _parse_config(m, line)
    upper = line.upper()
    if upper.startswith("OK"):
        return {"type": "response", "ok": True, "text": line, "cfg_error": False}
    if upper.startswith("ERR"):
        return {"type": "response", "ok": False, "text": line, "cfg_error": False}

    sections = [s.strip() for s in line.split("|")]
    head = dict(_KV.findall(sections[0]))
    if "mode" not in head or "sel" not in head:
        return {"type": "message", "text": line, "cfg_error": "cfg!" in line}

    out: dict[str, Any] = {
        "type": "status",
        "uptime_ms": _value(head["ms"]) if "ms" in head else None,
        "mode": head["mode"].upper(),
        "selected": head["sel"].upper(),
    }
    for sec in sections[1:]:
        sm = _SECTION.match(sec)
        if not sm:
            continue
        name = sm.group(1).upper()
        r: dict[str, Any] = {k: _value(v) for k, v in _KV.findall(sec[sm.end():])}
        r["cfg_error"] = sm.group(2) is not None
        # Normalised field names (keep originals too, for forward compatibility).
        if "q" in r:
            r["quality_pct"] = r["q"]
        if "last" in r and isinstance(r["last"], int | float):
            r["last_ms"] = r["last"]
        r["ever_received"] = r.get("last") not in ("-", None)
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
    """Build a status line exactly as the firmware's ``printStatus`` does (sim/tests)."""
    out = f"ms={uptime_ms} mode={mode} sel={sel}"
    for name in RADIOS:
        r = radios[name]
        last = f"{r['last_ms']}ms" if r.get("last_ms") is not None else "-"
        flag = "(cfg!)" if r.get("cfg_error") else ""
        out += f" | {name}{flag} q={r['q']:.1f}% rx={r['rx']} miss={r['miss']} last={last}"
    return out


def format_config(radio: str, ok: bool, freq_mhz: int, chan: int, sent: bytes,
                  read: bytes | None) -> str:
    """Build a config line exactly as the firmware's ``printConfig`` does (sim/tests)."""
    def hx(b: bytes) -> str:
        return "".join(f"{x:02X} " for x in b)

    read_s = hx(read) if read else "(no reply)"
    return (f"CFG {radio} {'OK' if ok else 'FAIL'} {freq_mhz}MHz chan={chan} sent: {hx(sent)}"
            f" read: {read_s}").rstrip()
