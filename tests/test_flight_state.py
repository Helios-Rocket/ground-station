"""flight_state: fusion, event detection, mission clock (simulated two-stage flights)."""

import time

import pytest

from helios_gs.sim import flight as sim_flight
from tests.conftest import wait_for


def _drain_all(sub):
    out = []
    while True:
        b = sub.drain()
        if not b:
            return out
        out.extend(b)


DEMO_10X = {"flight": "demo", "time_scale": 10.0, "pad_s": 5.0}


@pytest.fixture
def two_stage_demo():
    """Real (non-overridden) two-stage demo flight, 10x speed, liftoff ~0.5 s in."""
    sim_flight.reset_shared_profile(None)
    yield
    sim_flight.configure()
    sim_flight.reset_shared_profile(None)


def _stack(make_station, **flight_opts):
    return make_station([
        {"name": "b_mega", "type": "altos", "vehicle": "booster",
         "port": "sim://telebt?model=mega&stage=booster&rate=50"},
        {"name": "s_mini", "type": "altos", "vehicle": "sustainer",
         "port": "sim://telebt?model=mini&stage=sustainer&rate=50"},
        {"name": "s_apro", "type": "apro", "vehicle": "sustainer",
         "port": "sim://apro?stage=sustainer&rate=50"},
        {"name": "s_fw", "type": "featherweight", "vehicle": "sustainer",
         "port": "sim://featherweight?stage=sustainer&rate=10"},
        {"name": "fs", "type": "flight_state", "vehicle": "ground", "rate_hz": 50,
         "landing_still_s": 1.0, **flight_opts},
    ], sim=DEMO_10X, location={"lat": 35.35, "lon": -117.81, "alt_m": 620.0})


@pytest.mark.timeout(60)
def test_two_stage_flight_events_detected_in_order(make_station, two_stage_demo):
    gs = _stack(make_station)
    events = gs.bus.subscribe("event.flight", maxsize=1000)
    veh = gs.bus.subscribe("vehicle.*", maxsize=100_000)
    gs.start()
    fs = gs.plugin("fs")
    booster = sim_flight.shared_profile("booster")
    # Booster lands at ~(5 + 103) / 10 s; wait for it, plus sustainer apogee.
    assert wait_for(lambda: "landing" in fs.tracks["booster"].events, timeout=25)
    assert wait_for(lambda: "apogee" in fs.tracks["sustainer"].events, timeout=10)
    got = [(e.data["vehicle"], e.data["event"]) for e in _drain_all(events)]
    b = [e for v, e in got if v == "booster"]
    s = [e for v, e in got if v == "sustainer"]
    assert b[0] == "liftoff" and b.index("burnout") < b.index("apogee") < b.index("main") < b.index("landing")
    assert "separation" in b and "separation" in s
    assert s.index("liftoff") < s.index("burnout") < s.index("ignition") < s.index("apogee")
    assert "mach1" in s and "max_q" in s  # demo sustainer reaches ~M1.2
    # T-0 was set automatically at liftoff; event times are relative to it.
    ev = fs.event_log
    lift = next(e for e in ev if e["event"] == "liftoff")
    assert fs.mode == "flight" and fs.t0 == pytest.approx(lift["t_wall"], abs=0.2)
    apo = next(e for e in ev if e["vehicle"] == "booster" and e["event"] == "apogee")
    assert apo["t_plus"] == pytest.approx(booster.t_apogee / 10, abs=0.6)
    # Fused vehicle states: both stages, sensible values and attitude sources.
    states = {}
    for m in _drain_all(veh):
        states.setdefault(m.data["vehicle"], []).append(m.data)
    sus = states["sustainer"]
    assert max(x["max_alt_agl"] for x in sus) > 3000
    assert any((x.get("attitude") or {}).get("source") == "imu" for x in sus)  # APro quaternion
    bst = states["booster"]
    assert any((x.get("attitude") or {}).get("source") == "tilt" for x in bst)  # TeleMega orient
    last = sus[-1]
    assert last["lat"] == pytest.approx(35.35, abs=0.2) and last["range_m"] > 0
    assert 0 <= last["bearing_deg"] < 360 and last["mach"] is not None


def _fake_station(make_station, **opts):
    """flight_state fed by hand-published messages from fake sources."""
    gs = make_station([
        {"name": "fs", "type": "flight_state", "rate_hz": 100,
         "sources": {"sustainer": ["hi", "lo"], "booster": ["bb"]}, **opts},
    ], location={"lat": 35.35, "lon": -117.81, "alt_m": 620.0})
    gs.start()
    return gs, gs.plugin("fs")


def test_fusion_prefers_priority_then_freshness(make_station):
    gs, fs = _fake_station(make_station, max_age_s=0.5)
    sub = gs.bus.subscribe("vehicle.sustainer", maxsize=10_000)
    gs.bus.publish("telemetry.lo", {"height_m": 100.0, "speed_mps": 5.0}, source="lo")
    gs.bus.publish("telemetry.hi", {"height_m": 200.0}, source="hi")
    assert wait_for(lambda: fs.latest.get("sustainer", {}).get("alt_agl") == 200.0)
    assert fs.latest["sustainer"]["vvel"] == 5.0  # only "lo" has it
    time.sleep(0.6)  # "hi" goes stale ...
    gs.bus.publish("telemetry.lo", {"height_m": 110.0}, source="lo")
    assert wait_for(lambda: fs.latest["sustainer"]["alt_agl"] == 110.0)  # ... fresh "lo" wins
    # GPS-only altitude: AGL derived from the station elevation.
    gs.bus.publish("position.bb", {"lat": 35.36, "lon": -117.8, "alt_m": 1620.0, "fix": 3}, source="bb")
    assert wait_for(lambda: fs.latest.get("booster", {}).get("alt_agl") == pytest.approx(1000.0))
    # Corrupt packets and the ground station's own GPS are ignored.
    gs.bus.publish("telemetry.hi", {"height_m": 9999.0, "crc_ok": False}, source="hi")
    gs.bus.publish("position.bb.gs", {"lat": 1.0, "lon": 2.0, "alt_m": 0.0}, source="bb")
    time.sleep(0.1)
    assert fs.latest["booster"]["lat"] == 35.36
    assert sub.drain()


def test_velocity_attitude_estimate_when_no_imu(make_station):
    gs, fs = _fake_station(make_station)
    lat, lon = 35.35, -117.81
    for i in range(12):  # climbing at 200 m/s, drifting east at ~50 m/s
        gs.bus.publish("position.lo", {"lat": lat, "lon": lon + i * 0.00055 * 0.1 / 0.1 * 0.1,
                                       "alt_m": 1000.0 + 20 * i, "vvel_mps": 200.0, "fix": 3},
                       source="lo")
        time.sleep(0.1)
    a = fs.latest["sustainer"].get("attitude")
    assert a and a["source"] == "velocity" and a["estimated"]
    assert 5 < a["tilt_deg"] < 30 and 45 < a["heading_deg"] < 135  # leaning east


def test_mission_clock_commands(make_station):
    gs, fs = _fake_station(make_station, max_age_s=0.3)
    mission = gs.bus.subscribe("mission.*", maxsize=10_000)
    gs.send_command("fs", "countdown", seconds=60)
    assert wait_for(lambda: fs.mode == "countdown")
    gs.send_command("fs", "hold")
    assert wait_for(lambda: fs.mode == "hold")
    held = fs.hold_left
    time.sleep(0.3)
    assert fs.mission_state()["t_plus"] == pytest.approx(-held)  # clock frozen while holding
    gs.send_command("fs", "resume")
    assert wait_for(lambda: fs.mode == "countdown")
    assert fs.t0 - time.time() == pytest.approx(held, abs=0.3)
    gs.send_command("fs", "set_t0", in_s=0.2)
    assert wait_for(lambda: fs.mode == "flight", timeout=2)  # countdown reached zero
    # Liftoff detection doesn't move a T-0 that is already in flight mode.
    t0 = fs.t0
    gs.bus.publish("telemetry.hi", {"height_m": 500.0, "accel_mps2": 80.0}, source="hi")
    assert wait_for(lambda: "liftoff" in fs.tracks["sustainer"].events)
    assert fs.t0 == t0
    time.sleep(0.4)  # that data goes stale: stale data must not re-trigger liftoff
    gs.send_command("fs", "recycle")
    assert wait_for(lambda: fs.mode == "idle" and fs.t0 is None and not fs.event_log)
    assert any(m.data["mode"] == "hold" for m in mission.drain())
    gs.send_command("fs", "bogus")  # unknown commands are logged, not fatal
    gs.send_command("fs", "hold")  # hold while idle: ignored
    assert wait_for(lambda: fs.mode == "idle")


def test_manual_t0_mode_does_not_auto_start(make_station):
    gs, fs = _fake_station(make_station, t0_mode="manual")
    gs.bus.publish("telemetry.hi", {"height_m": 500.0, "accel_mps2": 80.0}, source="hi")
    assert wait_for(lambda: "liftoff" in fs.tracks["sustainer"].events)
    assert fs.t0 is None and fs.mode == "idle"
    assert fs.event_log[0]["t_plus"] is None


def test_plan_windows():
    from pydantic import ValidationError

    from helios_gs.services.flight import PlanEvent

    assert PlanEvent(event="apogee", t_min=60, t_max=80).t == 70  # a window alone: its middle
    assert PlanEvent(event="apogee", t=72, t_min=60, t_max=80).t == 72
    bad_plans = ({"event": "apogee"}, {"event": "apogee", "t_min": 60},
                 {"event": "x", "t": 1, "t_min": 5, "t_max": 2})
    for bad in bad_plans:
        with pytest.raises(ValidationError):
            PlanEvent(**bad)
