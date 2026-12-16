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


def test_parse_firmware_cfg_flag_attached_to_letter():
    # printStatus(): '(cfg!)' directly after the letter, 'last=-' if never received.
    line = ("ms=5 mode=FORCED sel=B | A(cfg!) q=0.0% rx=0 miss=7 last=- | "
            "B q=100.0% rx=3 miss=0 last=12ms")
    p = div.parse_line(line)
    assert p["mode"] == "FORCED" and p["selected"] == "B"
    a, b = p["radio_a"], p["radio_b"]
    assert a["cfg_error"] and a["quality_pct"] == 0.0 and a["miss"] == 7  # stats NOT lost
    assert a["last"] == "-" and not a["ever_received"] and "last_ms" not in a
    assert not b["cfg_error"] and b["last_ms"] == 12 and b["ever_received"]


def test_parse_unknown_extra_keys_kept():
    p = div.parse_line("ms=1 mode=AUTO sel=A | A q=50.0% rx=1 miss=1 last=5ms snr=7 | B q=0.0% "
                       "rx=0 miss=2 last=-")
    assert p["radio_a"]["snr"] == 7


@pytest.mark.parametrize("line", ["", "  "])
def test_blank(line):
    assert div.parse_line(line) is None


@pytest.mark.parametrize("line", [
    "random boot text", "ms=1 sel=A", "mode=AUTO", "| | |", "ms=x mode= sel=", "\x00\xff garbage",
])
def test_non_status_lines_become_messages(line):
    p = div.parse_line(line)
    assert p is None or p["type"] in ("message", "status")


def test_parse_config_lines():
    ok = div.parse_line("CFG A OK 915MHz chan=53 sent: 00 00 3A 35 44  read: C0 00 00 3A 35 44 ")
    assert ok["type"] == "config" and ok["radio"] == "A" and ok["ok"] and not ok["cfg_error"]
    assert ok["freq_mhz"] == 915 and ok["chan"] == 53
    assert ok["sent"] == [0x00, 0x00, 0x3A, 0x35, 0x44]
    assert ok["read"] == [0xC0, 0x00, 0x00, 0x3A, 0x35, 0x44]
    noreply = div.parse_line("CFG B FAIL 915MHz chan=15 sent: 00 00 3A 0F 44  read: (no reply)")
    assert noreply["cfg_error"] and noreply["no_reply"] and noreply["read"] == []
    out = div.parse_line("CFG B FAIL: 960 MHz is outside this module's range, not written")
    assert out["cfg_error"] and out["freq_mhz"] == 960 and "outside" in out["reason"]


@pytest.mark.parametrize("line,ok", [("OK forced A", True), ("OK auto", True),
                                     ("OK stats cleared", True),
                                     ("ERR commands: A, B, AUTO, ?, CFG, RESET", False)])
def test_parse_command_replies(line, ok):
    p = div.parse_line(line)
    assert p["type"] == "response" and p["ok"] is ok


def test_format_round_trip():
    radios = {"A": {"q": 97.25, "rx": 10, "miss": 1, "last_ms": 40},
              "B": {"q": 50.0, "rx": 5, "miss": 6, "last_ms": None, "cfg_error": True}}
    line = div.format_status(999, "AUTO", "A", radios)
    assert "| B(cfg!) q=50.0%" in line and "last=-" in line
    p = div.parse_line(line)
    assert p["radio_a"]["quality_pct"] == pytest.approx(97.2, abs=0.06)
    assert p["radio_b"]["cfg_error"] and p["radio_b"]["last"] == "-"
    cfg = div.format_config("B", False, 915, 15, bytes([0, 0, 0x3A, 15, 0x44]), None)
    assert cfg == "CFG B FAIL 915MHz chan=15 sent: 00 00 3A 0F 44  read: (no reply)"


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
    assert p.config["A"]["ok"] and p.config["B"]["ok"]  # boot report + CFG on connect
    assert p.latest["selected"] == "A"  # B is lossy, auto keeps A
    gs.send_command("div", "select_b")
    assert wait_for(lambda: p.latest["selected"] == "B" and p.latest["mode"] == "FORCED")
    assert "OK forced B" in p.messages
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
    assert p.config["B"]["cfg_error"] and p.config["B"]["no_reply"]
    assert p.latest["radio_b"]["cfg_error"] and "rx" in p.latest["radio_b"]


def test_low_quality_on_selected_radio_is_not_healthy(make_station):
    gs = make_station([{"name": "div", "type": "e32_diversity",
                        "port": "sim://e32div?rate=20&loss_a=0.9&loss_b=0.9"}])
    gs.start()
    p = gs.plugin("div")
    assert wait_for(lambda: "low link quality" in p.status.detail, timeout=5)
    assert p.status.state is State.WAITING
