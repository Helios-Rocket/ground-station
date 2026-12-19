"""Protocol parsers: known-good vectors, malformed input, and fuzzing (must never raise unexpectedly)."""

import os
import random
import struct

import pytest

from helios_gs.protocols import altos, apro
from helios_gs.protocols import featherweight as fw
from helios_gs.protocols.tracker import TrackerCodec, clamp_el, normalize_az

GPS_STAT_BODY = (
    "@ GPS_STAT 203 2020 11 15 16:49:43.094 CRC_OK TRK secondTrk Alt 5676 lt 39.55612 "
    "ln -105.10319 Vel 0 -1 0 Fix 3 # 14 12 6 2 000_00_00 123_45_33 000_00_00"
)


# ------------------------------------------------------------------ featherweight
def test_crc16_buypass_check_value():
    # Standard catalogue check value for CRC-16/BUYPASS over "123456789".
    assert fw.crc16_buypass(b"123456789") == 0xFEE8


def test_gps_stat_parse():
    p = fw.parse_line(fw.make_line(GPS_STAT_BODY))
    assert p["type"] == "GPS_STAT" and p["crc_ok"] is True and p["link_crc_ok"] is True
    assert p["unit"] == "TRK" and p["lora_id"] == "secondTrk"
    assert p["lat"] == pytest.approx(39.55612) and p["lon"] == pytest.approx(-105.10319)
    assert p["alt_m"] == pytest.approx(5676 * 0.3048)
    assert p["fix"] == 3 and p["sats"] == 14 and p["sats_40db"] == 2
    assert (123, 45, 33) in p["sat_info"]
    pos = fw.position_from_packet(p)
    assert pos["lat"] == p["lat"] and pos["fix"] == 3


def test_crc_mismatch_flagged_not_dropped():
    line = fw.make_line(GPS_STAT_BODY).replace("39.55612", "39.55613")
    p = fw.parse_line(line)
    assert p["crc_ok"] is False and p["lat"] == pytest.approx(39.55613)


def test_crc_including_label_variant_accepted():
    body = GPS_STAT_BODY + " CRC:"
    line = f"{body} {fw.crc16_buypass(body.encode()):04X}"
    assert fw.parse_line(line)["crc_ok"] is True


def test_no_fix_gives_no_position():
    p = fw.parse_line(fw.make_line(GPS_STAT_BODY.replace("Fix 3", "Fix 0")))
    assert fw.position_from_packet(p) is None


def test_rx_nomtk_labeled_fields_with_duplicates():
    line = ("@ RX_NOMTK 202 2020 6 17 17:50:56.860 CRC_ERR Rx NomTrk RLY-19-Whip PkRx 143 "
            "PkTx 38 RSSI -124 SNR -20 AckRx 0 AckTx 0 RSSI -50 SNR +0 SF 11 frq 908599976 "
            "trk_B_V 4102 -69 C CRC: EFD0")
    p = fw.parse_line(line)
    assert p["link_crc_ok"] is False
    assert p["rssi"] == -124 and p["rssi_2"] == -50 and p["pkrx"] == 143
    assert p["lora_id"] == "RLY-19-Whip" and p["trk_b_v"] == 4102


@pytest.mark.parametrize("line", [
    "", "   ", "FWT\x00\x01binary", "garbage", "@", "@ GPS_STAT", "@ GPS_STAT x y z",
    "@ GPS_STAT 203 2020 11 15 16:49:43 CRC_OK TRK id Alt", "@ GPS_STAT 1 2 3 4 5 CRC: ZZZZ",
])
def test_featherweight_malformed_never_raises(line):
    fw.parse_line(line)


def test_featherweight_bad_header_is_not_a_packet():
    assert fw.parse_line("@ GPS_STAT x y z 1 2") is None
    assert fw.parse_line("@ \x01\x02 1 2 3 4 5") is None


def test_featherweight_truncated_gps_stat_reports_error():
    p = fw.parse_line("@ GPS_STAT 203 2020 11 15 16:49:43.094 CRC_OK TRK id Alt 100 lt")
    assert "parse_error" in p


def test_featherweight_fuzz():
    rng = random.Random(1)
    good = fw.make_line(GPS_STAT_BODY)
    for _ in range(3000):
        s = list(good)
        for _ in range(rng.randint(1, 8)):
            s[rng.randrange(len(s))] = chr(rng.randrange(32, 127))
        fw.parse_line("".join(s)[: rng.randint(0, len(s))])


def test_featherweight_commands():
    assert fw.cmd_set_state(8) == b"?state 08\r\n"
    assert fw.cmd_set_freq(915000000) == b"set freq 915000000\r\n"


# -------------------------------------------------------------------------- altos
def test_altos_location_round_trip():
    pkt = altos.build_location(1234, 500, 32.990254, -106.975359, 1401, nsats=9, climb_mps=12.5)
    line = altos.make_telem_line(pkt, rssi_dbm=-42.5)
    p = altos.parse_telem_line(line)
    assert p["type"] == "location" and p["serial"] == 1234 and p["tick"] == 500
    assert p["lat"] == pytest.approx(32.990254, abs=1e-7)
    assert p["lon"] == pytest.approx(-106.975359, abs=1e-7)
    assert p["alt_m"] == 1401 and p["nsats"] == 9 and p["gps_valid"]
    assert p["climb_rate_mps"] == pytest.approx(12.5)
    assert p["rssi_dbm"] == -42.5 and p["crc_ok"]
    assert altos.position_from_packet(p)["lat"] == p["lat"]


def test_altos_doc_example_line_header():
    # Example prefix from the AltOS doc: len 0x22, serial 0x014f, tick 0x0b08, type 0x05
    pkt = bytes.fromhex("4f01080b05") + bytes(27)
    p = altos.parse_telem_line(altos.make_telem_line(pkt))
    assert p["serial"] == 0x014F and p["tick"] == 0x0B08 and p["type"] == "location"


def test_altos_mega_kalman_and_mini():
    p = altos.parse_telem_line(altos.make_telem_line(
        altos.build_mega_kalman(5, 1, "boost", 812, 230.5, 98.25)))
    assert p["state"] == "boost" and p["height_m"] == 812
    assert p["speed_mps"] == pytest.approx(230.5) and p["accel_mps2"] == pytest.approx(98.25)
    assert 0 < p["v_batt"] < 20
    p = altos.parse_telem_line(altos.make_telem_line(
        altos.build_mini3(6, 1, "drogue", 3000, -20, -9.8, pres_pa=70000, temp_c=-5.5)))
    assert p["type"] == "telemini_v3_sensor" and p["state"] == "drogue"
    assert p["pres_pa"] == pytest.approx(70000) and p["temp_c"] == pytest.approx(-5.5)


def test_altos_all_packet_types_decode_without_error():
    rng = random.Random(0)
    for ptype in list(altos.PACKET_TYPES) + [0x7F]:
        pkt = altos.build_header(1, 2, ptype) + bytes(rng.randrange(256) for _ in range(27))
        p = altos.parse_telem_line(altos.make_telem_line(pkt))
        assert p["packet_type"] == ptype


def test_altos_crc_flag_and_errors():
    line = altos.make_telem_line(altos.build_location(1, 1, 1, 1, 1), crc_ok=False)
    p = altos.parse_telem_line(line)
    assert p["crc_ok"] is False and altos.position_from_packet(p) is None
    bad = line[:-2] + ("00" if line[-2:] != "00" else "01")
    with pytest.raises(altos.AltosError):
        altos.parse_telem_line(bad)
    with pytest.raises(altos.AltosError):
        altos.parse_telem_line("TELEM zz")
    with pytest.raises(altos.AltosError):
        altos.parse_telem_line("TELEM")
    assert altos.parse_telem_line("some other chatter") is None


def test_altos_short_packet_rejected():
    body = bytes([12]) + bytes(10) + b"\x00\x80"
    line = "TELEM " + (body + bytes([altos.checksum(body[1:])])).hex()
    with pytest.raises(altos.AltosError):
        altos.parse_telem_line(line)


# --------------------------------------------------------------------------- apro
def test_crc_ccitt_check_value():
    assert apro.crc16_ccitt(b"123456789") == 0x29B1


def test_apro_round_trip_byte_by_byte():
    frames = [apro.encode_telemetry(i, 100.0 + i, 5, 1, 32.9, -106.9, 3) for i in range(50)]
    stream = b"".join(frames)
    f = apro.AProFramer()
    got = []
    for b in stream:  # worst case: one byte at a time
        got += f.feed(bytes([b]))
    assert len(got) == 50
    assert apro.decode(*got[7])["time_ms"] == 7


def test_apro_resync_after_garbage_and_corruption():
    good = apro.encode_telemetry(1, 1, 1, 1, 1, 1, 1)
    corrupt = bytearray(good)
    corrupt[8] ^= 0xFF
    stream = os.urandom(100).replace(apro.SYNC, b"") + good + bytes(corrupt) + b"\xa5" + good
    f = apro.AProFramer()
    got = f.feed(stream)
    assert len(got) == 2
    assert f.crc_errors >= 1


def test_apro_split_sync_word():
    good = apro.encode_frame(0x02, b"hi")
    f = apro.AProFramer()
    assert f.feed(b"xx" + good[:1]) == []
    assert f.feed(good[1:]) == [(0x02, b"hi")]


def test_apro_oversize_length_is_false_sync():
    f = apro.AProFramer()
    fake = apro.SYNC + struct.pack("<BH", 1, 60000)
    good = apro.encode_frame(3, b"x")
    assert f.feed(fake + good) == [(3, b"x")]


def test_apro_unknown_and_short_payload():
    assert apro.decode(0x42, b"\x01")["payload_hex"] == "01"
    assert "parse_error" in apro.decode(0x01, b"\x00")


def test_apro_fuzz_never_raises():
    rng = random.Random(3)
    f = apro.AProFramer()
    for _ in range(500):
        f.feed(bytes(rng.randrange(256) for _ in range(rng.randrange(64))))
    assert len(f._buf) < 4096 + 16  # buffer cannot grow unbounded on garbage


# ------------------------------------------------------------------------ tracker
def test_tracker_codec():
    c = TrackerCodec()
    assert c.point(359.999, 45.0) == b"POINT 360.00 45.00\n"
    assert c.decode("POS 12.5 30.25 enabled") == {"type": "pos", "az": 12.5, "el": 30.25,
                                                  "state": "enabled"}
    assert c.decode("ack point") == {"type": "ack", "command": "POINT"}
    assert c.decode("ERR limit")["type"] == "error"
    assert c.decode("POS x y")["type"] == "error"
    assert c.decode("") is None and c.decode("hello") is None
    assert c.decode("POS 1 2 moving 10.5 20") == {
        "type": "pos", "az": 1.0, "el": 2.0, "state": "moving", "device_target": [10.5, 20.0]}
    assert c.decode("ID HELIOS-TRACKER 1.0.0 1 north") == {
        "type": "id", "model": "HELIOS-TRACKER", "firmware": "1.0.0", "protocol": "1",
        "name": "north"}
    assert c.decode("CFG az.Speed 60") == {"type": "cfg", "key": "az.speed", "value": "60"}
    assert c.decode("# help text")["type"] == "comment"
    assert c.jog(-1, 2.5) == b"JOG -1.00 2.50\n" and c.zero(0, 90) == b"ZERO 0.00 90.00\n"
    assert c.set("az.kind", "enc") == b"SET az.kind enc\n" and c.get("rate") == b"GET rate\n"
    for bad in (("", 1), ("a b", 1), ("k", ""), ("k", "1\nRESET")):
        with pytest.raises(ValueError):
            c.set(*bad)


@pytest.mark.parametrize("az,exp", [(0, 0), (360, 0), (-10, 350), (725, 5), (359.5, 359.5)])
def test_normalize_az(az, exp):
    assert normalize_az(az) == pytest.approx(exp)


def test_clamp_el():
    assert clamp_el(-5) == -5 and clamp_el(95) == 95 and clamp_el(200) == 180 and clamp_el(-190) == -180
    assert clamp_el(-5, 0, 90) == 0 and clamp_el(95, 0, 90) == 90


def test_altos_builders_saturate_out_of_range_values():
    p = altos.parse_telem_line(altos.make_telem_line(
        altos.build_location(1, 1, 32.9, -106.9, 50_000, climb_mps=480, speed_mps=1000)))
    assert p["alt_m"] == 32767 and p["climb_rate_mps"] == pytest.approx(327.67)
    p = altos.parse_telem_line(altos.make_telem_line(
        altos.build_mega_kalman(1, 1, "boost", 40_000, 3000, -3000)))
    assert p["height_m"] == 32767 and p["speed_mps"] == pytest.approx(32767 / 16)


def test_featherweight_only_documented_responses():
    assert fw.parse_line("+state")["type"] == "RESPONSE"
    assert fw.parse_line("+DT4 Nov 7 2020")["type"] == "RESPONSE"
    assert fw.parse_line("+\x13garbage") is None
