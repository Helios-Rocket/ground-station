"""APro ("Arjun protocol") binary framing (PLACEHOLDER, real spec TBD).

Used by the WINTER diversity receiver MCU and, provisionally, the Eos
telemetry/control serial link. Until the real spec exists this module defines
a robust, generic framing so the whole pipeline (framer, resync, CRC,
recording, UI) can be built and stress-tested now:

    0xA5 0x5A | type (u8) | length (u16 LE) | payload (length bytes) | CRC16 (u16 LE)

CRC is CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over ``type`` +
``length`` + ``payload``. The framer resynchronises on garbage by scanning for
the next sync word, so a corrupted byte costs one frame, not the stream.

Payload type 0x01 ("telemetry") is a placeholder layout::

    <I fff ff B : time_ms, height_m (AGL), speed_mps (vertical), accel_mps2, lat, lon (f32), state

Type 0x02 ("attitude"): ``<I 4f 3f``: time_ms, quaternion (w, x, y, z, body ->
ENU as defined in :mod:`helios_gs.core.attitude`), body rates (deg/s).

When the real spec lands, update :data:`DECODERS` (and the framer, if needed).
"""

from __future__ import annotations

import struct
from typing import Any

SYNC = b"\xa5\x5a"
HDR = struct.Struct("<BH")  # type, length
MAX_PAYLOAD = 4096


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def encode_frame(ptype: int, payload: bytes) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("payload too large")
    body = HDR.pack(ptype, len(payload)) + payload
    return SYNC + body + struct.pack("<H", crc16_ccitt(body))


class AProFramer:
    """Incremental decoder: feed arbitrary byte chunks, get complete frames out."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.crc_errors = 0
        self.resyncs = 0  # bytes skipped looking for sync

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        """Return list of ``(type, payload)`` for every valid frame completed by ``data``."""
        self._buf += data
        out = []
        buf = self._buf
        while True:
            i = buf.find(SYNC)
            if i < 0:
                # Keep a trailing 0xA5 in case the sync word is split across chunks.
                keep = 1 if buf.endswith(SYNC[:1]) else 0
                self.resyncs += len(buf) - keep
                del buf[: len(buf) - keep]
                break
            if i > 0:
                self.resyncs += i
                del buf[:i]
            if len(buf) < 2 + HDR.size:
                break
            ptype, length = HDR.unpack_from(buf, 2)
            if length > MAX_PAYLOAD:
                self.resyncs += 1
                del buf[:1]  # false sync; skip it
                continue
            total = 2 + HDR.size + length + 2
            if len(buf) < total:
                break
            body = bytes(buf[2 : 2 + HDR.size + length])
            (crc,) = struct.unpack_from("<H", buf, total - 2)
            if crc16_ccitt(body) == crc:
                out.append((ptype, body[HDR.size :]))
                del buf[:total]
            else:
                self.crc_errors += 1
                del buf[:1]  # resync from the next byte
        return out


TELEM = struct.Struct("<IfffffB")


def decode_telemetry(payload: bytes) -> dict[str, Any]:
    t, alt, vel, acc, lat, lon, state = TELEM.unpack_from(payload)
    return {"time_ms": t, "height_m": alt, "speed_mps": vel, "accel_mps2": acc,
            "lat": lat, "lon": lon, "state": state}


def encode_telemetry(t_ms: int, alt: float, vel: float, acc: float, lat: float, lon: float,
                     state: int) -> bytes:
    return encode_frame(0x01, TELEM.pack(t_ms, alt, vel, acc, lat, lon, state))


#: Placeholder attitude message (0x02): <I 4f 3f> time_ms, quaternion w x y z
#: (body -> ENU, see core.attitude), body rates x y z (deg/s).
ATTITUDE = struct.Struct("<I4f3f")


def decode_attitude(payload: bytes) -> dict[str, Any]:
    t, qw, qx, qy, qz, gx, gy, gz = ATTITUDE.unpack_from(payload)
    return {"time_ms": t, "q": [qw, qx, qy, qz], "rates_dps": [gx, gy, gz]}


def encode_attitude(t_ms: int, q: tuple[float, float, float, float],
                    rates_dps: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> bytes:
    return encode_frame(0x02, ATTITUDE.pack(t_ms, *q, *rates_dps))


DECODERS = {0x01: ("telemetry", decode_telemetry), 0x02: ("attitude", decode_attitude)}


def decode(ptype: int, payload: bytes) -> dict[str, Any]:
    name, fn = DECODERS.get(ptype, (f"type_0x{ptype:02x}", None))
    out: dict[str, Any] = {"type": name, "crc_ok": True}
    if fn is None:
        out["payload_hex"] = payload.hex()
        return out
    try:
        out.update(fn(payload))
    except struct.error as e:
        out["parse_error"] = str(e)
    return out
