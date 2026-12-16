"""End-to-end: simulated devices -> sources -> bus -> recorders, plus reconnect & replay."""

import time

import pytest

from helios_gs.core.plugin import State
from helios_gs.core.rawlog import read_raw_log
from helios_gs.sinks.recorders import read_jsonl
from helios_gs.sources.serial_base import LineFramer
from tests.conftest import wait_for


def test_line_framer_edge_cases():
    f = LineFramer(max_line=10)
    assert f.feed(b"ab") == []
    assert f.feed(b"c\r\nde\n\n\nf") == [b"abc", b"de"]
    assert f.feed(b"\n") == [b"f"]
    assert f.feed(b"x" * 25) == [b"x" * 10, b"x" * 10]
    assert f.feed(b"\n") == [b"x" * 5]
    assert f.overlong == 2


def test_featherweight_sim_end_to_end(make_station):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"},
        {"name": "raw", "type": "raw_recorder"},
        {"name": "rec", "type": "jsonl_recorder"},
    ])
    pos = gs.bus.subscribe("position.fw")
    gs_pos = gs.bus.subscribe("position.fw.gs")
    gs.start()
    assert wait_for(lambda: len(pos) >= 5 and len(gs_pos) >= 1)
    assert wait_for(lambda: gs.plugin("fw").status.state is State.OK)
    p = pos.drain()[-1].data
    assert 35.2 < p["lat"] < 35.5 and p["fix"] == 3  # FAR
    gs.stop()
    recs = read_jsonl(gs.session_dir / "telemetry.jsonl")
    assert any(r["topic"] == "telemetry.fw" and r["data"]["type"] == "GPS_STAT" for r in recs)
    raw = b"".join(r.data for r in read_raw_log(gs.session_dir / "raw" / "fw.hgsraw"))
    assert b"@ GPS_STAT" in raw


def test_altos_sim_requires_monitor_command_and_decodes(make_station):
    gs = make_station([
        {"name": "mega", "type": "altos", "port": "sim://telebt?model=mega&rate=50",
         "frequency_khz": 434550},
        {"name": "mini", "type": "altos", "port": "sim://telebt?model=mini&rate=50"},
    ])
    tel = gs.bus.subscribe("telemetry.*")
    pos = gs.bus.subscribe("position.mega")
    gs.start()
    assert wait_for(lambda: len(pos) >= 1, timeout=5)
    msgs = tel.drain()
    types = {(m.topic, m.data["type"]) for m in msgs}
    assert ("telemetry.mega", "telemega_kalman") in types
    assert ("telemetry.mini", "telemini_v3_sensor") in types
    ser = gs.plugin("mega")._ser
    assert b"c F 434550\n" in bytes(ser.written) and b"m 20\n" in bytes(ser.written)


def test_corrupted_stream_counts_errors_but_keeps_going(make_station):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=200&corrupt=0.3"},
        {"name": "alt", "type": "altos", "port": "sim://telebt?rate=200&corrupt=0.3"},
        {"name": "ap", "type": "apro", "port": "sim://apro?rate=200&noise=7"},
    ])
    gs.start()
    time.sleep(1.5)
    for name in ("fw", "alt", "ap"):
        c = gs.plugin(name).status.counters
        assert c.get("packets", 0) > 50, (name, c)
    assert gs.plugin("fw").status.counters.get("crc_errors", 0) > 0
    assert gs.plugin("alt").status.counters.get("crc_errors", 0) > 0


def test_missing_port_waits_and_does_not_crash(make_station):
    gs = make_station([{"name": "x", "type": "featherweight", "port": "/dev/does-not-exist-123",
                        "reconnect_s": 0.05}])
    gs.start()
    assert wait_for(lambda: gs.plugin("x").status.counters.get("connects", 0) == 0
                    and "cannot open" in gs.plugin("x").status.detail)
    assert gs.plugin("x").status.state is State.WAITING


def test_reconnect_after_device_disappears(make_station):
    gs = make_station([{"name": "fw", "type": "featherweight",
                        "port": "sim://featherweight?rate=50", "reconnect_s": 0.05}])
    gs.start()
    p = gs.plugin("fw")
    assert wait_for(lambda: p.status.counters.get("packets", 0) > 3)
    p._ser.close()  # yank the cable
    assert wait_for(lambda: p.status.counters.get("connects", 0) >= 2)
    n = p.status.counters["packets"]
    assert wait_for(lambda: p.status.counters["packets"] > n + 3)


def test_record_then_replay_reproduces_packets(make_station, tmp_path):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=100"},
        {"name": "raw", "type": "raw_recorder"},
    ])
    tel = gs.bus.subscribe("telemetry.fw")
    gs.start()
    time.sleep(0.6)
    gs.stop()
    original = [m.data["time"] for m in tel.drain()]
    assert len(original) > 20
    path = gs.session_dir / "raw" / "fw.hgsraw"

    gs2 = make_station([{"name": "fw", "type": "featherweight", "port": f"replay://{path}?speed=0"}])
    tel2 = gs2.bus.subscribe("telemetry.fw")
    gs2.start()
    assert wait_for(lambda: len(tel2) >= len(original))
    gs2.stop()
    assert [m.data["time"] for m in tel2.drain()][: len(original)] == original


def test_commands_reach_device(make_station):
    gs = make_station([{"name": "fw", "type": "featherweight", "port": "sim://featherweight"}])
    gs.start()
    p = gs.plugin("fw")
    assert p.connected.wait(2)
    gs.send_command("fw", "set_state", state=8)
    gs.send_command("fw", "raw", text="?DT4\r\n")
    assert wait_for(lambda: b"?state 08" in bytes(p._ser.written) and b"?DT4" in bytes(p._ser.written))
    with pytest.raises(KeyError):
        gs.send_command("nope", "x")


@pytest.mark.stress
def test_high_rate_flood_no_loss(make_station):
    """20k lines/s for 3 s through parse + both recorders: nothing dropped."""
    gs = make_station([
        {"name": "flood", "type": "featherweight", "port": "sim://flood?rate=20000",
         "publish_frames": False},
        {"name": "raw", "type": "raw_recorder"},
        {"name": "rec", "type": "jsonl_recorder", "patterns": ["telemetry.*"]},
    ])
    gs.start()
    time.sleep(3.0)
    sim = gs.plugin("flood")._ser
    gs.stop()
    sent = sim.sent
    got = gs.plugin("flood").status.counters["packets"]
    rate = got / 3.0
    print(f"flood: sent={sent} parsed={got} ({rate:,.0f} lines/s) bus dropped={gs.bus.total_dropped()}")
    assert sim.overflowed == 0
    assert got >= sent * 0.98  # the tail may still be in flight when we stop
    assert gs.bus.total_dropped() == 0
    w = gs.plugin("rec")
    print("rec", w.status.counters, gs.bus.topic_counts.get("telemetry.flood"))
    assert w.status.counters["records"] == got
