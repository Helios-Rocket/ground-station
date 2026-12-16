"""Featherweight GPS Tracker ground station USB text protocol.

Source: Featherweight ``gs_data_cmds_2020nov15.xlsx`` ("GS Text Output
Details", "GS Commands" and "Notes" sheets), linked from the GPS Tracker
product page.

* Serial: 115200 8N1, no flow control.
* Every packet is a space-delimited ASCII line::

    @ GPS_STAT 203 2020 11 15 16:49:43.094 CRC_OK TRK secondTrk Alt 5676 lt 39.55612
      ln -105.10319 Vel 0 -1 0 Fix 3 # 14 12 6 2 000_00_00 ... CRC: 95DF

  ``@``, packet type, packet length, year, month, day, time, then
  type-specific fields, ending with ``CRC: <hex>``.
* The trailing CRC is CRC-16/BUYPASS (poly 0x8005, init 0, no reflection,
  no xor-out) over the text from ``@`` up to the last non-space character
  before the CRC. Because "before the CRC" is ambiguous about whether the
  ``CRC:`` label is included, :func:`check_crc` accepts either.
* Lines beginning with ``FWT`` are Bluetooth-module traffic and must be
  ignored.

This parser never raises on malformed input: it returns ``None`` for
non-packets and sets ``parse_error`` for packets it could only partly decode,
because a ground station must keep going on garbled radio data.
"""

from __future__ import annotations

import re
from typing import Any

FT_TO_M = 0.3048

#: Labels that precede a value in the generic field extractor.
_LABELS = {
    "Alt", "lt", "ln", "PkRx", "PkSnt", "PkTx", "p_RSSI", "AckRx", "AckSnt", "AckTx",
    "a_RSSI", "FndRx", "FndSnt", "f_RSSI", "SF", "f", "frq", "freq", "RSSI", "SNR",
    "Relay_dAlt", "Relay_Dist:", "Fnd_mv:", "Fnd_mV:", "Rly_mV:", "trk_B_V", "Ch", "odd:",
    "dur:", "Time2FF:", "####Time2FF:",
}

FIX_TYPES = {0: "none", 2: "2D", 3: "3D"}
RESPONSE_PREFIXES = ("+state", "+save", "+DT4")
_TYPE_RE = re.compile(r"[A-Z][A-Z0-9_]{2,15}")


def _crc16_table() -> list[int]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) if crc & 0x8000 else (crc << 1)
        table.append(crc & 0xFFFF)
    return table


_TABLE = _crc16_table()


def crc16_buypass(data: bytes, crc: int = 0) -> int:
    """CRC-16/BUYPASS (a.k.a. CRC-16/UMTS): poly 0x8005, init 0, MSB-first."""
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ _TABLE[((crc >> 8) ^ b) & 0xFF]
    return crc


def make_line(body: str) -> str:
    """Append a valid ``CRC: XXXX`` to ``body`` (used by the simulator and tests)."""
    body = body.rstrip()
    return f"{body} CRC: {crc16_buypass(body.encode('ascii')):04X}"


def check_crc(line: str) -> bool | None:
    """Verify a line's trailing CRC. ``None`` if the line has no CRC field."""
    idx = line.rfind("CRC:")
    if idx < 0:
        return None
    tail = line[idx + 4 :].split()
    if not tail:
        return None
    try:
        want = int(tail[0], 16)
    except ValueError:
        return False
    start = line.find("@")
    start = max(start, 0)
    without_label = line[start:idx].rstrip().encode("ascii", "replace")
    with_label = line[start : idx + 4].encode("ascii", "replace")
    return want in (crc16_buypass(without_label), crc16_buypass(with_label))


def _num(tok: str) -> float | int | None:
    try:
        return int(tok)
    except ValueError:
        try:
            return float(tok)
        except ValueError:
            return None


def _norm(label: str) -> str:
    return label.strip("#:").lower()


def parse_line(line: str) -> dict[str, Any] | None:
    """Parse one Featherweight line into a dict, or ``None`` if it is not a packet."""
    line = line.strip()
    if not line or line.startswith("FWT"):
        return None
    if line.startswith(RESPONSE_PREFIXES):
        # Documented command responses only; anything else starting with '+'
        # is noise (a binary glitch must not become a "packet").
        return {"type": "RESPONSE", "text": line, "crc_ok": None}
    if not line.startswith("@"):
        return None

    toks = line.split()
    # Header: @ TYPE LEN YEAR MONTH DAY TIME. Anything else is noise, not a packet.
    if len(toks) < 7 or not _TYPE_RE.fullmatch(toks[1]):
        return None
    try:
        length, y, mo, d = int(toks[2]), int(toks[3]), int(toks[4]), int(toks[5])
    except ValueError:
        return None
    out: dict[str, Any] = {"type": toks[1], "crc_ok": check_crc(line), "length": length,
                           "date": f"{y:04d}-{mo:02d}-{d:02d}", "time": toks[6]}

    body = toks[7:]
    if "CRC:" in body:
        body = body[: len(body) - 1 - body[::-1].index("CRC:")]
    if body and body[0] in ("CRC_OK", "CRC_ERR"):
        out["link_crc_ok"] = body[0] == "CRC_OK"

    try:
        if out["type"] == "GPS_STAT":
            _parse_gps_stat(body, out)
        else:
            _extract_labeled(body, out)
    except (IndexError, ValueError) as e:
        out["parse_error"] = f"{type(e).__name__}: {e}"
    return out


def _extract_labeled(body: list[str], out: dict[str, Any]) -> None:
    """Generic ``Label value`` extraction; repeated labels get ``_2``, ``_3`` suffixes."""
    for i, tok in enumerate(body[:-1]):
        if tok in _LABELS:
            val = _num(body[i + 1].lstrip(":"))
            if val is None:
                continue
            key = _norm(tok)
            n = 2
            base = key
            while key in out:
                key = f"{base}_{n}"
                n += 1
            out[key] = val
    # Things like 'Relay: <id>', 'Rx NomTrk <id>' carry a sender ID.
    for marker in ("Relay:", "NomTrk", "GS_Coord", "CoordFound", "Trk"):
        if marker in body:
            j = body.index(marker) + 1
            if j < len(body):
                out.setdefault("lora_id", body[j])
            break


def _parse_gps_stat(body: list[str], out: dict[str, Any]) -> None:
    # body: CRC_OK TRK <id> Alt <ft> lt <lat> ln <lon> Vel <h> <hdg> <up> Fix <f> # <n> a b c sats...
    out["unit"] = body[1]  # TRK = tracker, GS = ground station, FND = found (lost rocket)
    out["lora_id"] = body[2]
    i = body.index("Alt")
    out["alt_ft"] = float(body[i + 1])
    out["alt_m"] = out["alt_ft"] * FT_TO_M
    out["lat"] = float(body[body.index("lt") + 1])
    out["lon"] = float(body[body.index("ln") + 1])
    v = body.index("Vel")
    out["hvel_fps"] = float(body[v + 1])
    out["heading_deg"] = float(body[v + 2])
    out["vvel_fps"] = float(body[v + 3])
    f = body.index("Fix")
    out["fix"] = int(body[f + 1])
    out["fix_name"] = FIX_TYPES.get(out["fix"], str(out["fix"]))
    h = body.index("#")
    out["sats"] = int(body[h + 1])
    out["sats_24db"] = int(body[h + 2])
    out["sats_32db"] = int(body[h + 3])
    out["sats_40db"] = int(body[h + 4])
    sats = []
    for tok in body[h + 5 :]:
        parts = tok.split("_")
        if len(parts) == 3 and all(p.lstrip("-").isdigit() for p in parts):
            sats.append(tuple(int(p) for p in parts))  # (az, el, dB)
    out["sat_info"] = sats


def position_from_packet(pkt: dict[str, Any]) -> dict[str, Any] | None:
    """Normalised ``position.*`` payload from a GPS_STAT packet with a 2D/3D fix."""
    if pkt.get("type") != "GPS_STAT" or "lat" not in pkt or pkt.get("fix", 0) < 2:
        return None
    if pkt["lat"] == 0 and pkt["lon"] == 0:
        return None
    return {
        "lat": pkt["lat"],
        "lon": pkt["lon"],
        "alt_m": pkt["alt_m"],
        "fix": pkt["fix"],
        "sats": pkt.get("sats"),
        "unit": pkt.get("unit"),
        "id": pkt.get("lora_id"),
        "vvel_mps": pkt.get("vvel_fps", 0.0) * FT_TO_M,
        "hvel_mps": pkt.get("hvel_fps", 0.0) * FT_TO_M,
    }


# ------------------------------------------------------------------- commands
def cmd_set_state(state: int) -> bytes:
    """``?state NN``: 00 GS default, 08 monitor (no acks), 11 coordination-only."""
    return f"?state {state:02d}\r\n".encode()


def cmd_set_freq(hz: int) -> bytes:
    return f"set freq {hz}\r\n".encode()


def cmd_info() -> bytes:
    return b"?DT4\r\n"
