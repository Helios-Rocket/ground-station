"""Teensy dual-E32 diversity receiver control port: parser, commands, end-to-end with sim."""

import pytest

from helios_gs.core.plugin import State
from helios_gs.protocols import e32_diversity as div
from tests.conftest import wait_for

EXAMPLE = ("ms=12345 mode=AUTO sel=A | A q=98.5% rx=120 miss=2 last=350ms | "
           "B q=91.0% rx=114 miss=8 last=350ms")


def test_parse_documented_example():
    p = div.parse_line(EXAMPLE)
    assert p["type"] == "status" and p["uptime_ms"] == 12345
    assert p["mode"] == "AUTO" and p["selected"] == "A"
    a, b = p["radio_a"], p["radio_b"]
    assert a["quality_pct"] == 98.5 and a["rx"] == 120 and a["miss"] == 2 and a["last_ms"] == 350
    assert b["quality_pct"] == 91.0 and b["miss"] == 8 and not b["cfg_error"]


def test_parse_cfg_flag_never_and_extra_keys():
    line = ("ms=5 mode=MANUAL sel=b | A q=0.0% rx=0 miss=0 last=never (cfg!) | "
            "B q=100% rx=3 miss=0 last=12ms snr=7")
    p = div.parse_line(line)
    assert p["selected"] == "B"
    assert p["radio_a"]["cfg_error"] and p["radio_a"]["last"] == "never"
    assert "last_ms" not in p["radio_a"]
    assert p["radio_b"]["quality_pct"] == 100 and p["radio_b"]["snr"] == 7


@pytest.mark.parametrize("line", ["", "  "])
def test_blank(line):
    assert div.parse_line(line) is None


@pytest.mark.parametrize("line", [
    "E32 diversity receiver ready", "CFG radio A: FAIL (cfg!)", "ms=1 sel=A",
    "mode=AUTO", "| | |", "ms=x mode= sel=", "\x00\xff garbage",
])
def test_non_status_lines_become_messages(line):
    p = div.parse_line(line)
    assert p is None or p["type"] in ("message", "status")


def test_cfg_failure_message_flagged():
    assert div.parse_line("CFG radio B: FAIL (cfg!)")["cfg_error"] is True
    assert div.parse_line("CFG radio A: OK")["cfg_error"] is False


def test_format_round_trip():
    radios = {"A": {"q": 97.25, "rx": 10, "miss": 1, "last_ms": 40},
              "B": {"q": 50.0, "rx": 5, "miss": 6, "last_ms": None, "cfg_error": True}}
    p = div.parse_line(div.format_status(999, "AUTO", "A", radios))
    assert p["radio_a"]["quality_pct"] == pytest.approx(97.2, abs=0.06)
    assert p["radio_b"]["cfg_error"] and p["radio_b"]["last"] == "never"


def test_encode_commands():
    assert div.encode_command("select_a") == b"A\n"
    assert div.encode_command("auto", "\r\n") == b"AUTO\r\n"
    assert div.encode_command("status") == b"?\n"
    with pytest.raises(ValueError):
        div.encode_command("launch")


def test_end_to_end_status_and_commands(make_station):
    gs = make_station([{"name": "div", "type": "e32_diversity",
                        "port": "sim://e32div?rate=20&loss_a=0.01&loss_b=0.5",
                        "start_mode": "auto"}])
    tel = gs.bus.subscribe("telemetry.div")
    gs.start()
    p = gs.plugin("div")
    assert wait_for(lambda: p.latest is not None and p.status.state is State.OK)
    assert any("CFG radio A" in m for m in p.messages)  # config requested on connect
    assert p.latest["selected"] == "A"  # B is lossy, auto keeps A
    gs.send_command("div", "select_b")
    assert wait_for(lambda: p.latest["selected"] == "B" and p.latest["mode"] == "MANUAL")
    gs.send_command("div", "auto")
    assert wait_for(lambda: p.latest["mode"] == "AUTO" and p.latest["selected"] == "A")
    gs.send_command("div", "reset")
    assert wait_for(lambda: p.latest["radio_a"]["rx"] < 30)
    written = bytes(p._ser.written)
    assert b"AUTO\n" in written and b"CFG\n" in written and b"B\n" in written
    assert any(m.data["type"] == "status" for m in tel.drain())


def test_config_failure_shows_error(make_station):
    gs = make_station([{"name": "div", "type": "e32_diversity",
                        "port": "sim://e32div?rate=20&cfgfail=b"}])
    gs.start()
    p = gs.plugin("div")
    assert wait_for(lambda: p.status.state is State.ERROR and "CONFIG FAILED: B" in p.status.detail)
    assert p.status.counters.get("cfg_errors", 0) >= 1


def test_low_quality_on_selected_radio_is_not_healthy(make_station):
    gs = make_station([{"name": "div", "type": "e32_diversity",
                        "port": "sim://e32div?rate=20&loss_a=0.9&loss_b=0.9"}])
    gs.start()
    p = gs.plugin("div")
    assert wait_for(lambda: "low link quality" in p.status.detail, timeout=5)
    assert p.status.state is State.WAITING
