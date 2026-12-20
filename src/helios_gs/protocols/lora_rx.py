"""The WINTER LoRa receiver (``firmware/WINTER_LoRa_Receiver``, a Feather 32u4 RFM9x).

Text lines from the receiver::

    ID HELIOS-LORA-RX 1.0
    CFG freq=915000000 sf=7 bw=250000 cr=5 pre=12 sync=0x12 crc=0 iq=0 [radio=FAIL]
    PKT -78 9.25 32 A55A0118...                 rssi dBm, snr dB, length, payload hex
    STAT ms=12345 rx=120 last=350 rssi=-78 snr=9.25 noise=-110     (last/rssi/snr "-" = none yet)
    OK set sf / OK stats cleared / ERR ...

Commands: ``HELLO``, ``CFG``, ``?``, ``RESET``, ``SET <key> <value>``. **The parser, the
simulator (``sim://lora``) and the firmware's print functions must agree.**
"""

from __future__ import annotations

from typing import Any

#: Radio settings the receiver accepts with SET, and WINTER's values.
WINTER_RADIO: dict[str, int] = {"freq": 915_000_000, "sf": 7, "bw": 250_000, "cr": 5,
                                "pre": 12, "sync": 0x12, "crc": 0, "iq": 0}
COMMANDS = {"hello": "HELLO", "config": "CFG", "status": "?", "reset": "RESET"}


def _num(v: str) -> int | float | None:
    if v == "-":
        return None
    try:
        return int(v, 0)
    except ValueError:
        return float(v)


def _pairs(toks: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for t in toks:
        k, sep, v = t.partition("=")
        if sep:
            try:
                out[k] = _num(v)
            except ValueError:
                out[k] = v
    return out


def parse_line(line: str) -> dict[str, Any] | None:
    """One line from the receiver; ``None`` for a blank line."""
    text = line.strip()
    toks = text.split()
    if not toks:
        return None
    kind = toks[0].upper()
    try:
        if kind == "PKT" and len(toks) >= 4:
            data = bytes.fromhex(toks[4]) if len(toks) >= 5 else b""
            n = int(toks[3])
            if len(data) != n:
                return {"type": "error", "text": f"packet length {len(data)} != {n}: {text[:60]}"}
            return {"type": "packet", "rssi_dbm": int(toks[1]), "snr_db": float(toks[2]), "data": data}
        if kind == "STAT":
            return {"type": "status", **_pairs(toks[1:])}
        if kind == "CFG":
            cfg = _pairs(toks[1:])
            return {"type": "config", "radio_ok": cfg.pop("radio", None) != "FAIL", **cfg}
        if kind == "ID":
            return {"type": "id", "model": toks[1] if len(toks) > 1 else "",
                    "firmware": toks[2] if len(toks) > 2 else ""}
    except ValueError:
        return {"type": "error", "text": f"malformed: {text[:80]}"}
    if kind == "OK":
        return {"type": "response", "ok": True, "text": text}
    if kind == "ERR":
        return {"type": "response", "ok": False, "text": text}
    return {"type": "message", "text": text}


def encode_command(cmd: str) -> bytes:
    return (COMMANDS[cmd] + "\n").encode()


def encode_set(key: str, value: int) -> bytes:
    if key not in WINTER_RADIO:
        raise ValueError(f"unknown radio setting {key!r}; known: {sorted(WINTER_RADIO)}")
    return f"SET {key} {int(value)}\n".encode()


# ------------------------------------------------- formatting (simulator, tests)
def format_packet(rssi_dbm: int, snr_db: float, data: bytes) -> str:
    return f"PKT {rssi_dbm} {snr_db:.2f} {len(data)} {data.hex().upper()}"


def format_status(ms: int, rx: int, last_ms: int | None, rssi: int | None, snr: float | None,
                  noise: int) -> str:
    def opt(v: Any, fmt: str = "{}") -> str:
        return "-" if v is None else fmt.format(v)

    return (f"STAT ms={ms} rx={rx} last={opt(last_ms)} rssi={opt(rssi)} "
            f"snr={opt(snr, '{:.2f}')} noise={noise}")


def format_config(r: dict[str, int], radio_ok: bool = True) -> str:
    return (f"CFG freq={r['freq']} sf={r['sf']} bw={r['bw']} cr={r['cr']} pre={r['pre']} "
            f"sync=0x{r['sync']:02X} crc={r['crc']} iq={r['iq']}" + ("" if radio_ok else " radio=FAIL"))
