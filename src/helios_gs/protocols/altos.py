"""Altus Metrum AltOS telemetry as received by a TeleBT / TeleDongle over USB.

Reference: https://altusmetrum.org/AltOS/doc/telemetry.html

In monitor mode the receiver prints one line per packet::

    TELEM <hex bytes>

The hex decodes to ``[len] [32-byte packet] [rssi] [lqi/status] [checksum]``:

* ``rssi``: signed byte, ``dBm = rssi / 2 - 74``.
* ``lqi``: bit 7 set means the radio CRC was correct; bits 0-6 are the LQI.
* ``checksum = (0x5a + sum(bytes[1:-1])) & 0xff``.

Every 32-byte packet starts with a 5-byte header: ``serial`` (u16),
``tick`` (u16, 1/100 s), ``type`` (u8). All multi-byte fields are
little-endian.

Receiver commands (from AltOS ``AltosLink``; **verify against your
firmware**, they are configurable in the plugin): ``m 0`` stops monitoring,
``m 20`` starts monitoring 32-byte (0x20) packets, ``c F <kHz>`` sets
the frequency.
"""

from __future__ import annotations

import struct
from typing import Any

PACKET_LEN = 32

FLIGHT_STATES = [
    "startup", "idle", "pad", "boost", "fast", "coast", "drogue", "main", "landed",
    "invalid", "test",
]

PACKET_TYPES = {
    0x01: "telemetrum_v1_sensor",
    0x02: "telemini_v1_sensor",
    0x03: "telenano_sensor",
    0x04: "configuration",
    0x05: "location",
    0x06: "satellite",
    0x07: "companion",
    0x08: "telemega_imu",
    0x09: "telemega_kalman",
    0x0A: "telemetrum_v2_sensor",
    0x0B: "telemetrum_v2_calibration",
    0x11: "telemini_v3_sensor",
    0x12: "telemega_imu",
    0x13: "telemega_imu",
    0x14: "telemega_imu",
    0x15: "telemega_kalman",
}

GPS_MODES = {"N": "not valid", "A": "autonomous", "D": "differential", "E": "estimated",
             "M": "manual", "S": "simulated"}


class AltosError(ValueError):
    pass


def _state(n: int) -> str:
    return FLIGHT_STATES[n] if 0 <= n < len(FLIGHT_STATES) else f"state{n}"


def mega_voltage(raw: int, adc_lo_k: float) -> float:
    """TeleMega ADC to volts: ``raw/4095 * 3.3 * (100k + lo)/lo`` (doc section 4)."""
    return raw / 4095 * 3.3 * (100 + adc_lo_k) / adc_lo_k


def checksum(data: bytes) -> int:
    return (0x5A + sum(data)) & 0xFF


def make_telem_line(packet: bytes, rssi_dbm: float = -60.0, crc_ok: bool = True,
                    lqi: int = 0x29) -> str:
    """Build a ``TELEM`` line (used by the simulator and tests)."""
    if len(packet) != PACKET_LEN:
        raise ValueError("packet must be 32 bytes")
    rssi = int(round((rssi_dbm + 74) * 2))
    rssi_b = struct.pack("<b", max(-128, min(127, rssi)))
    status = (0x80 if crc_ok else 0) | (lqi & 0x7F)
    body = bytes([PACKET_LEN + 2]) + packet + rssi_b + bytes([status])
    return "TELEM " + (body + bytes([checksum(body[1:])])).hex()


def parse_telem_line(line: str) -> dict[str, Any] | None:
    """Parse a receiver line. ``None`` for non-TELEM chatter; raises :class:`AltosError` on corruption."""
    line = line.strip()
    if not line.startswith("TELEM"):
        return None
    parts = line.split()
    if len(parts) != 2:
        raise AltosError("TELEM line without hex payload")
    try:
        b = bytes.fromhex(parts[1])
    except ValueError as e:
        raise AltosError(f"bad hex: {e}") from None
    if len(b) < 4:
        raise AltosError("too short")
    if checksum(b[1:-1]) != b[-1]:
        raise AltosError("line checksum mismatch")
    packet = b[1:-3]
    rssi_raw = struct.unpack("<b", b[-3:-2])[0]
    status = b[-2]
    meta = {
        "rssi_dbm": rssi_raw / 2 - 74,
        "crc_ok": bool(status & 0x80),
        "lqi": status & 0x7F,
    }
    if len(packet) != PACKET_LEN:
        raise AltosError(f"packet length {len(packet)} != 32")
    out = decode_packet(packet)
    out.update(meta)
    return out


def decode_packet(p: bytes) -> dict[str, Any]:
    """Decode a 32-byte AltOS packet into engineering units."""
    serial, tick, ptype = struct.unpack_from("<HHB", p, 0)
    out: dict[str, Any] = {
        "serial": serial,
        "tick": tick,
        "packet_type": ptype,
        "type": PACKET_TYPES.get(ptype, f"unknown_0x{ptype:02x}"),
    }
    dec = _DECODERS.get(ptype)
    if dec:
        dec(p, out)
    else:
        out["payload_hex"] = p[5:].hex()
    return out


def _sensor_v1(p: bytes, o: dict) -> None:
    (state, accel, pres, temp, v_batt, sense_d, sense_m, acceleration, speed, height,
     ground_pres, ground_accel, accel_p, accel_m) = struct.unpack_from("<B13h", p, 5)
    o.update(state=_state(state), accel_raw=accel, pres_raw=pres, temp_raw=temp,
             v_batt_raw=v_batt, sense_d=sense_d, sense_m=sense_m,
             accel_mps2=acceleration / 16, speed_mps=speed / 16, height_m=height,
             ground_pres_raw=ground_pres)


def _config(p: bytes, o: dict) -> None:
    (dev_type, flight, cmaj, cmin, apogee_delay, main_deploy, log_max) = struct.unpack_from(
        "<BHBBHHH", p, 5)
    o.update(device_type=dev_type, flight=flight, config_version=f"{cmaj}.{cmin}",
             apogee_delay_s=apogee_delay, main_deploy_m=main_deploy, flight_log_max_kb=log_max,
             callsign=p[16:24].split(b"\0")[0].decode("ascii", "replace"),
             version=p[24:32].split(b"\0")[0].decode("ascii", "replace"))


def _location(p: bytes, o: dict) -> None:
    (flags, alt, lat, lon, yr, mo, dy, hr, mi, se, pdop, hdop, vdop, mode, gspeed, climb,
     course) = struct.unpack_from("<BhiiBBBBBBBBBBHhB", p, 5)
    o.update(
        nsats=flags & 0x0F, gps_valid=bool(flags & 0x10), gps_running=bool(flags & 0x20),
        date_valid=bool(flags & 0x40), course_valid=bool(flags & 0x80),
        alt_m=alt, lat=lat / 1e7, lon=lon / 1e7,
        gps_time=f"20{yr:02d}-{mo:02d}-{dy:02d}T{hr:02d}:{mi:02d}:{se:02d}Z",
        pdop=pdop / 5, hdop=hdop / 5, vdop=vdop / 5,
        mode=GPS_MODES.get(chr(mode), chr(mode) if 32 <= mode < 127 else str(mode)),
        ground_speed_mps=gspeed / 100, climb_rate_mps=climb / 100, course_deg=course * 2,
    )


def _satellite(p: bytes, o: dict) -> None:
    n = min(p[5], 12)
    o["channels"] = n
    o["sats"] = [(p[6 + 2 * i], p[7 + 2 * i]) for i in range(n)]  # (svid, C/N1)


def _companion(p: bytes, o: dict) -> None:
    o.update(board_id=p[5], update_period_s=p[6] / 100, companion_channels=p[7],
             companion_data=list(struct.unpack_from("<12H", p, 8))[: min(p[7], 12)])


def _mega_imu(p: bytes, o: dict) -> None:
    (orient, accel, pres, temp, ax, ay, az, gx, gy, gz, mx, my, mz) = struct.unpack_from(
        "<Bhih9h", p, 5)
    o.update(orient_deg=orient, accel_raw=accel, pres_pa=pres / 10, temp_c=temp / 100,
             accel_xyz_raw=(ax, ay, az), gyro_xyz_raw=(gx, gy, gz), mag_xyz_raw=(mx, my, mz),
             gyro_dps=tuple(round(g / MEGA_GYRO_LSB_PER_DPS, 2) for g in (gx, gy, gz)))


def _mega_kalman(p: bytes, o: dict) -> None:
    (state, v_batt, v_pyro) = struct.unpack_from("<Bhh", p, 5)
    sense = struct.unpack_from("<6b", p, 10)
    (ground_pres, ground_accel, accel_p, accel_m, acceleration, speed, height) = (
        struct.unpack_from("<ihhhhhh", p, 16))
    lo = 27.0 if o["packet_type"] == 0x09 else 12.0
    o.update(state=_state(state), v_batt=mega_voltage(v_batt, lo),
             v_pyro=mega_voltage(v_pyro, lo), sense_raw=sense, ground_pres_pa=ground_pres / 10,
             accel_mps2=acceleration / 16, speed_mps=speed / 16, height_m=height)


def _tm2_sensor(p: bytes, o: dict) -> None:
    (state, accel, pres, temp, acceleration, speed, height, v_batt, sense_d, sense_m) = (
        struct.unpack_from("<Bhihhhhhhh", p, 5))
    o.update(state=_state(state), accel_raw=accel, pres_pa=pres / 10, temp_c=temp / 100,
             accel_mps2=acceleration / 16, speed_mps=speed / 16, height_m=height,
             v_batt_raw=v_batt, sense_d=sense_d, sense_m=sense_m)


def _tm2_cal(p: bytes, o: dict) -> None:
    ground_pres, ground_accel, ap, am = struct.unpack_from("<ihhh", p, 8)
    o.update(ground_pres_pa=ground_pres / 10, ground_accel_raw=ground_accel,
             accel_plus_g=ap, accel_minus_g=am)


def _mini3_sensor(p: bytes, o: dict) -> None:
    (state, v_batt, sense_a, sense_m, pres, temp, acceleration, speed, height) = (
        struct.unpack_from("<Bhhhihhhh", p, 5))
    o.update(state=_state(state), v_batt_raw=v_batt, sense_a=sense_a, sense_m=sense_m,
             pres_pa=pres / 10, temp_c=temp / 100, accel_mps2=acceleration / 16,
             speed_mps=speed / 16, height_m=height)


_DECODERS = {
    0x01: _sensor_v1, 0x02: _sensor_v1, 0x03: _sensor_v1,
    0x04: _config, 0x05: _location, 0x06: _satellite, 0x07: _companion,
    0x08: _mega_imu, 0x12: _mega_imu, 0x13: _mega_imu, 0x14: _mega_imu,
    0x09: _mega_kalman, 0x15: _mega_kalman,
    0x0A: _tm2_sensor, 0x0B: _tm2_cal, 0x11: _mini3_sensor,
}


def position_from_packet(pkt: dict[str, Any]) -> dict[str, Any] | None:
    """Normalised ``position.*`` payload from a valid location packet."""
    if pkt.get("type") != "location" or not pkt.get("gps_valid") or not pkt.get("crc_ok", True):
        return None
    return {
        "lat": pkt["lat"], "lon": pkt["lon"], "alt_m": float(pkt["alt_m"]),
        "fix": 3 if pkt.get("nsats", 0) >= 4 else 2, "sats": pkt.get("nsats"),
        "id": pkt.get("serial"), "vvel_mps": pkt.get("climb_rate_mps", 0.0),
        "hvel_mps": pkt.get("ground_speed_mps", 0.0),
    }


# ------------------------------------------------------------------ packet builders
def _i16(v: float) -> int:
    """Saturate to int16, as the wire format cannot represent more (e.g. climb > 327 m/s)."""
    return max(-32768, min(32767, int(v)))


def _u16(v: float) -> int:
    return max(0, min(65535, int(v)))


def build_header(serial: int, tick: int, ptype: int) -> bytes:
    return struct.pack("<HHB", serial, tick & 0xFFFF, ptype)


def build_location(serial: int, tick: int, lat: float, lon: float, alt_m: float,
                   nsats: int = 8, climb_mps: float = 0.0, speed_mps: float = 0.0) -> bytes:
    flags = (min(nsats, 15) & 0x0F) | 0x10 | 0x20 | 0x40 | 0x80
    body = struct.pack("<BhiiBBBBBBBBBBHhB", flags, _i16(alt_m), int(lat * 1e7), int(lon * 1e7),
                       26, 6, 1, 12, 0, 0, 10, 5, 8, ord("A"), _u16(speed_mps * 100),
                       _i16(climb_mps * 100), 0)
    return (build_header(serial, tick, 0x05) + body).ljust(PACKET_LEN, b"\0")


def build_mega_kalman(serial: int, tick: int, state: str, height_m: float, speed_mps: float,
                      accel_mps2: float, v_batt_raw: int = 2400) -> bytes:
    body = struct.pack("<Bhh6bihhhhhh", FLIGHT_STATES.index(state), v_batt_raw, v_batt_raw,
                       0, 0, 0, 0, 0, 0, 1_000_000, 0, 0, 0, _i16(accel_mps2 * 16),
                       _i16(speed_mps * 16), _i16(height_m))
    return (build_header(serial, tick, 0x09) + body).ljust(PACKET_LEN, b"\0")


#: TeleMega IMU scales (MPU-6000 at +-16 g / +-2000 deg/s).
MEGA_ACCEL_LSB_PER_G = 2048.0
MEGA_GYRO_LSB_PER_DPS = 16.4


def build_mega_imu(serial: int, tick: int, orient_deg: float, accel_g: tuple[float, float, float] = (0, 0, 1),
                   gyro_dps: tuple[float, float, float] = (0, 0, 0), pres_pa: float = 94000,
                   temp_c: float = 20.0) -> bytes:
    """TeleMega sensor packet (0x08): ``orient`` is the tilt from vertical in degrees."""
    a = [_i16(g * MEGA_ACCEL_LSB_PER_G) for g in accel_g]
    w = [_i16(d * MEGA_GYRO_LSB_PER_DPS) for d in gyro_dps]
    body = struct.pack("<Bhih9h", max(0, min(255, int(round(orient_deg)))), a[2], int(pres_pa * 10),
                       _i16(temp_c * 100), *a, *w, 0, 0, 0)
    return (build_header(serial, tick, 0x08) + body).ljust(PACKET_LEN, b"\0")


def build_mini3(serial: int, tick: int, state: str, height_m: float, speed_mps: float,
                accel_mps2: float, pres_pa: float = 90000, temp_c: float = 20.0) -> bytes:
    body = struct.pack("<Bhhhihhhh", FLIGHT_STATES.index(state), 3000, 0, 0, int(pres_pa * 10),
                              _i16(temp_c * 100), _i16(accel_mps2 * 16), _i16(speed_mps * 16),
                       _i16(height_m))
    return (build_header(serial, tick, 0x11) + body).ljust(PACKET_LEN, b"\0")
