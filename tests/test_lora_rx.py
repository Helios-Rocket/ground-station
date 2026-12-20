"""WINTER LoRa receiver (Feather 32u4 RFM9x): line protocol, plugin, simulator."""

import pytest

from helios_gs.core.plugin import State
from helios_gs.protocols import apro
from helios_gs.protocols import lora_rx as lora
from tests.conftest import wait_for


def test_packet_round_trip():
    data = apro.encode_attitude(1234, (1.0, 0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    line = lora.format_packet(-87, 6.5, data)
    assert line.startswith("PKT -87 6.50 ")
    m = lora.parse_line(line + "\r\n")
    assert m == {"type": "packet", "rssi_dbm": -87, "snr_db": 6.5, "data": data}


def test_packet_length_mismatch_is_an_error():
    assert lora.parse_line("PKT -80 5.00 3 AABB")["type"] == "error"
    assert lora.parse_line("PKT -80 x 2 AABB")["type"] == "error"


def test_empty_packet():
    assert lora.parse_line("PKT -80 5.00 0")["data"] == b""


def test_status_round_trip_and_none_yet():
    m = lora.parse_line(lora.format_status(5000, 12, 340, -90, -2.25, -110))
    assert m == {"type": "status", "ms": 5000, "rx": 12, "last": 340, "rssi": -90,
                 "snr": -2.25, "noise": -110}
    m = lora.parse_line(lora.format_status(1000, 0, None, None, None, -111))
    assert m["last"] is None and m["rssi"] is None and m["snr"] is None


def test_config_round_trip():
    m = lora.parse_line(lora.format_config(lora.WINTER_RADIO))
    assert m["radio_ok"] is True
    assert {k: m[k] for k in lora.WINTER_RADIO} == lora.WINTER_RADIO
    assert lora.parse_line(lora.format_config(lora.WINTER_RADIO, radio_ok=False))["radio_ok"] is False


def test_firmware_lines():
    """Lines exactly as firmware/WINTER_LoRa_Receiver/src/main.cpp prints them."""
    assert lora.parse_line("ID HELIOS-LORA-RX 1.0") == {
        "type": "id", "model": "HELIOS-LORA-RX", "firmware": "1.0"}
    cfg = lora.parse_line("CFG freq=915000000 sf=7 bw=250000 cr=5 pre=12 sync=0x12 crc=0 iq=0")
    assert cfg["sync"] == 0x12 and cfg["bw"] == 250000
    assert lora.parse_line("OK set sf") == {"type": "response", "ok": True, "text": "OK set sf"}
    assert lora.parse_line("ERR bad value")["ok"] is False
    assert lora.parse_line("hello world")["type"] == "message"
    assert lora.parse_line("   ") is None


def test_encode():
    assert lora.encode_command("status") == b"?\n"
    assert lora.encode_set("sync", 0x34) == b"SET sync 52\n"
    with pytest.raises(ValueError):
        lora.encode_set("power", 20)


def test_end_to_end_packets_positions_and_link(make_station):
    gs = make_station([{"name": "w", "type": "lora_rx", "vehicle": "sustainer",
                        "port": "sim://lora?rate=20"}])
    tel = gs.bus.subscribe("telemetry.w")
    pos = gs.bus.subscribe("position.w")
    gs.start()
    p = gs.plugin("w")
    assert wait_for(lambda: p.status.state is State.OK and "RSSI" in p.status.detail)
    assert wait_for(lambda: p.latest is not None and p.config is not None)
    assert p.config["sf"] == 7 and p.config["bw"] == 250000 and p.config["radio_ok"]
    msgs = [m.data for m in tel.drain()]
    packets = [d for d in msgs if d.get("type") == "telemetry"]
    assert packets and all(isinstance(d["rssi_dbm"], int) and "snr_db" in d for d in packets)
    assert pos.drain()  # positions for auto-aim
    assert p.status.counters.get("crc_errors", 0) == 0
    written = bytes(p._ser.written)
    assert b"HELLO\n" in written and b"CFG\n" in written


def test_commands_and_set(make_station):
    gs = make_station([{"name": "w", "type": "lora_rx", "port": "sim://lora?rate=5",
                        "radio": {"sync": 0x34}}])
    gs.start()
    p = gs.plugin("w")
    assert wait_for(lambda: p.config is not None and p.config["sync"] == 0x34)
    gs.send_command("w", "set", key="sf", value=8)
    assert wait_for(lambda: p.config["sf"] == 8)
    assert "OK set sf" in p.messages
    gs.send_command("w", "reset")
    assert wait_for(lambda: "OK stats cleared" in p.messages)
    assert b"SET sync 52\n" in bytes(p._ser.written)


def test_missing_radio_is_an_error(make_station):
    gs = make_station([{"name": "w", "type": "lora_rx", "port": "sim://lora?fail=1"}])
    gs.start()
    p = gs.plugin("w")
    assert wait_for(lambda: p.status.state is State.ERROR and "radio" in p.status.detail)


def test_weak_signal_is_waiting(make_station):
    gs = make_station([{"name": "w", "type": "lora_rx", "port": "sim://lora?rate=20",
                        "min_rssi_dbm": 0}])
    gs.start()
    p = gs.plugin("w")
    assert wait_for(lambda: "weak signal" in p.status.detail)
    assert p.status.state is State.WAITING


def test_raw_payload_mode(make_station):
    gs = make_station([{"name": "w", "type": "lora_rx", "port": "sim://lora?rate=20",
                        "payload": "raw"}])
    tel = gs.bus.subscribe("telemetry.w")
    gs.start()
    assert wait_for(lambda: any(m.data.get("type") == "raw" for m in tel.drain()))
