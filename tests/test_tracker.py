"""Tracker device + auto-aim against the simulated tracker and simulated radios."""

import time

import pytest

from helios_gs.services.tracker import look_angles
from tests.conftest import wait_for

SITE = {"lat": 35.35, "lon": -117.81, "alt_m": 620.0}  # near FAR, where the sim flies


def test_look_angles_geometry():
    lat, lon, alt = SITE["lat"], SITE["lon"], SITE["alt_m"]
    az, el, rng = look_angles({"lat": lat + 0.01, "lon": lon, "alt_m": alt}, SITE)
    assert az == pytest.approx(0, abs=0.01) and el == pytest.approx(-0.05, abs=0.05)
    assert rng == pytest.approx(1109, rel=0.01)
    az, el, _ = look_angles({**SITE, "alt_m": alt + 3000.0}, SITE)
    assert el == pytest.approx(90, abs=0.01)
    az, el, _ = look_angles({"lat": lat, "lon": lon + 0.01, "alt_m": alt + 900.0}, SITE)
    assert az == pytest.approx(90, abs=0.1) and 40 < el < 50
    az, _, _ = look_angles({"lat": lat, "lon": lon - 0.01, "alt_m": alt}, SITE)
    assert az == pytest.approx(270, abs=0.1)


def _tracker(name="trk", **kw):
    return {"name": name, "type": "tracker", "port": "sim://tracker?slew=360&rate=50",
            "location": SITE, **kw}


def test_manual_commands_and_feedback(make_station):
    gs = make_station([_tracker()])
    st = gs.bus.subscribe("tracker.trk")
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    gs.send_command("trk", "point", az=90, el=45)  # not enabled yet -> device error
    assert wait_for(lambda: p.state["last_error"] == "disabled")
    gs.send_command("trk", "enable")
    gs.send_command("trk", "point", az=90, el=45)
    assert wait_for(lambda: p.state["az"] is not None and abs(p.state["az"] - 90) < 0.5
                    and abs(p.state["el"] - 45) < 0.5)
    gs.send_command("trk", "home")
    assert wait_for(lambda: abs(p.state["az"]) < 0.5 and abs(p.state["el"]) < 0.5)
    gs.send_command("trk", "disable")
    assert wait_for(lambda: p.state["device_state"] == "disabled")
    assert len(st.drain()) > 5


def test_point_is_clamped_and_wrapped(make_station):
    gs = make_station([_tracker(el_min=5, el_max=85)])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    gs.send_command("trk", "enable")
    gs.send_command("trk", "point", az=-30, el=120)
    assert wait_for(lambda: p.state["target"] == [330.0, 85.0])
    assert b"AXES -30.00 85.00" in bytes(p._ser.written)  # the station does the geometry


def test_bad_command_does_not_kill_plugin(make_station):
    gs = make_station([_tracker()])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    gs.send_command("trk", "set_mode", mode="bogus")
    gs.send_command("trk", "point", az="abc", el=1)
    gs.send_command("trk", "point")  # missing args
    gs.send_command("trk", "enable")
    assert wait_for(lambda: p.state["last_ack"] == "ENABLE")


def test_autoaim_follows_rocket_and_manual_override(make_station):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"},
        _tracker("ta", start_mode="auto"),
        _tracker("tb", start_mode="manual"),
        {"name": "aim", "type": "autoaim", "trackers": ["ta", "tb"], "rate_hz": 20,
         "sources": ["position.fw"]},
    ])
    gs.start()
    ta, tb = gs.plugin("ta"), gs.plugin("tb")
    assert ta.connected.wait(2) and tb.connected.wait(2)
    gs.send_command("ta", "enable")
    gs.send_command("tb", "enable")
    # ta should be driven to a positive elevation as the rocket climbs.
    assert wait_for(lambda: ta.state["target"] is not None and ta.state["el"] is not None
                    and ta.state["el"] > 1, timeout=8)
    assert tb.state["target"] is None  # manual tracker was never auto-pointed
    # Operator override on ta: manual point flips it to manual and sticks.
    gs.send_command("ta", "point", az=10, el=10)
    assert wait_for(lambda: ta.state["mode"] == "manual")
    time.sleep(0.5)  # auto-aim keeps running at 20 Hz meanwhile
    assert ta.state["target"] == [10.0, 10.0]
    assert "tb" not in gs.plugin("aim").last_sent
    # Back to auto: it resumes following.
    gs.send_command("ta", "set_mode", mode="auto")
    assert wait_for(lambda: ta.state["target"] != [10.0, 10.0])


def test_tracker_ignores_auto_point_in_manual_mode(make_station):
    gs = make_station([_tracker()])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    gs.bus.publish("cmd.trk", {"cmd": "point", "az": 5, "el": 5, "auto": True})
    assert wait_for(lambda: p.status.counters.get("auto_points_ignored", 0) == 1)
    assert p.state["target"] is None


def test_tracker_location_from_gps_topic(make_station):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"},
        {"name": "trk", "type": "tracker", "port": "sim://tracker", "location_topic": "position.fw.gs"},
    ])
    gs.start()
    assert wait_for(lambda: gs.plugin("trk").state["location"] is not None)


def test_firmware_protocol_extras(make_station):
    """HELLO on connect, settings, STOP/JOG/ZERO, the device's own target."""
    gs = make_station([_tracker(start_mode="auto")])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    assert wait_for(lambda: (p.state["device_id"] or {}).get("model") == "HELIOS-TRACKER")
    gs.send_command("trk", "enable")
    gs.send_command("trk", "point", az=40, el=20)
    assert wait_for(lambda: p.state["device_target"] == [40.0, 20.0])
    gs.send_command("trk", "jog", daz=5, **{"del": -5})
    assert wait_for(lambda: p.state["device_target"] == [45.0, 15.0])
    assert p.state["mode"] == "manual"  # a jog is an operator override
    gs.send_command("trk", "set_mode", mode="auto")
    gs.send_command("trk", "stop")
    assert wait_for(lambda: p.state["last_ack"] == "STOP")
    assert p.state["mode"] == "manual"  # so auto-aim does not start it again
    gs.send_command("trk", "zero", az=100, el=10)
    assert wait_for(lambda: p.state["az"] == pytest.approx(100, abs=0.01)
                    and p.state["el"] == pytest.approx(10, abs=0.01))
    gs.send_command("trk", "setting", key="north", value=12.5)
    assert wait_for(lambda: p.state["settings"].get("north") == "12.5")
    gs.send_command("trk", "setting", key="name")
    assert wait_for(lambda: p.state["settings"].get("name") == "sim")
    gs.send_command("trk", "setting", key="bad key", value=1)  # refused, plugin lives on
    gs.send_command("trk", "status")
    assert wait_for(lambda: p.status.counters.get("tx_bytes", 0) > 0)


def test_heartbeat_keeps_the_link_watchdog_happy(make_station):
    gs = make_station([
        {**_tracker("hb"), "port": "sim://tracker?rate=20&link=0.6", "heartbeat_s": 0.25},
        {**_tracker("quiet"), "port": "sim://tracker?rate=20&link=0.6", "heartbeat_s": 0},
    ])
    gs.start()
    hb, quiet = gs.plugin("hb"), gs.plugin("quiet")
    assert hb.connected.wait(2) and quiet.connected.wait(2)
    gs.send_command("hb", "enable")
    gs.send_command("quiet", "enable")
    assert wait_for(lambda: quiet.state["device_state"] == "nolink", timeout=4)
    assert hb.state["device_state"] == "idle"


def test_zero_on_pad_aims_the_pan_zero_at_the_pad(make_station):
    """Aim at the rocket (here with the sliders), press Zero on pad: north follows, auto-aim is right."""
    pad = {"lat": SITE["lat"] + 0.01, "lon": SITE["lon"] + 0.01, "alt_m": SITE["alt_m"]}
    gs = make_station([_tracker()], pad=pad)
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    pad_az = p.state["pad"]["az"]
    assert pad_az == pytest.approx(look_angles(pad, SITE)[0], abs=0.01) and 30 < pad_az < 60
    gs.send_command("trk", "enable")
    gs.send_command("trk", "axes", pan=20, tilt=0)  # the operator lines it up on the pad
    assert wait_for(lambda: p.state["az"] is not None and abs(p.state["az"] - 20) < 0.1)
    gs.send_command("trk", "zero_pad")
    assert wait_for(lambda: abs(p.state["az"] - pad_az) < 0.1)
    assert p.state["north"] == pytest.approx(pad_az - 20, abs=0.01)
    assert p.state["zero"]["pad"] and b"ZERO" not in bytes(p._ser.written)  # kept by the station
    gs.send_command("trk", "axes", pan=0, tilt=0)  # pan 0 now faces north + the zero
    assert wait_for(lambda: abs(p.state["az"] - (pad_az - 20)) < 0.1)
    assert p.state["target"] == [pytest.approx(pad_az - 20, abs=0.01), pytest.approx(p.state["pad"]["el"])]


def test_zero_on_pad_needs_a_pad(make_station):
    gs = make_station([_tracker()])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2) and p.state["pad"] is None
    gs.send_command("trk", "zero_pad")  # refused, the plugin lives on
    gs.send_command("trk", "status")
    assert wait_for(lambda: p.status.counters.get("tx_bytes", 0) > 0)
    assert b"ZERO" not in bytes(p._ser.written)


def test_autoaim_points_at_a_rocket_sitting_still(make_station):
    """Auto on, motors enabled after: it still turns to a rocket on the pad that never moves.

    Auto-aim remembered the points the tracker ignored (motors off) and sent nothing more
    until the rocket moved 0.2°: the tracker sat still, in AUTO, until liftoff.
    """
    import threading

    gs = make_station([_tracker("ta", start_mode="auto"),
                       {"name": "aim", "type": "autoaim", "trackers": ["ta"], "rate_hz": 20,
                        "sources": ["position.pad"]}])
    gs.start()
    ta = gs.plugin("ta")
    assert ta.connected.wait(2)
    stop = threading.Event()

    def sit():  # a rocket on the pad, 1 km north, reporting the same fix over and over
        while not stop.wait(0.05):
            gs.bus.publish("position.pad", {"lat": SITE["lat"] + 0.009, "lon": SITE["lon"],
                                            "alt_m": SITE["alt_m"]}, source="pad")

    threading.Thread(target=sit, daemon=True).start()
    try:
        time.sleep(0.5)  # auto-aim's points are ignored meanwhile: the motors are off
        assert ta.state["target"] is None
        gs.send_command("ta", "enable")
        assert wait_for(lambda: ta.state["target"] is not None and abs(ta.state["target"][0]) < 1, timeout=3)
    finally:
        stop.set()


def test_invert_polarity_per_axis(make_station):
    """A servo mounted the other way round: its commands and readings flip, nothing else."""
    gs = make_station([_tracker(invert_el=True)])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2) and p.state["invert"] == {"az": False, "el": True}
    gs.send_command("trk", "enable")
    gs.send_command("trk", "point", az=30, el=40)
    assert wait_for(lambda: p.state["el"] is not None and abs(p.state["el"] - 40) < 0.1
                    and abs(p.state["az"] - 30) < 0.1)
    assert b"AXES 30.00 -40.00" in bytes(p._ser.written)
    gs.send_command("trk", "set_invert", az=True, el=False)  # it goes back where it was meant to
    assert wait_for(lambda: b"AXES -30.00 40.00" in bytes(p._ser.written))
    assert wait_for(lambda: abs(p.state["az"] - 30) < 0.1 and abs(p.state["el"] - 40) < 0.1)
    gs.send_command("trk", "axes", pan=10, tilt=5)  # the sliders flip too
    assert wait_for(lambda: b"AXES -10.00 5.00" in bytes(p._ser.written))
    assert wait_for(lambda: p.state["pan"] is not None and abs(p.state["pan"] - 10) < 0.1)


def test_nudge_offsets_auto_aim_at_once(make_station):
    """The drag pad: an offset from the rocket, applied to auto points, re-aimed right away."""
    gs = make_station([_tracker(start_mode="auto", nudge_max_deg=10)])
    gs.start()
    p = gs.plugin("trk")
    assert p.connected.wait(2)
    gs.send_command("trk", "enable")
    assert wait_for(lambda: p.state["device_state"] != "disabled")
    gs.send_command("trk", "point", az=100, el=30, auto=True)
    assert wait_for(lambda: p.state["target"] == [100.0, 30.0])
    gs.send_command("trk", "nudge", daz=3, **{"del": -25})  # el clamps to the 10 deg limit
    assert wait_for(lambda: p.state["target"] == [103.0, 20.0])
    assert p.state["nudge"] == [3.0, -10.0] and p.state["mode"] == "auto"
    gs.send_command("trk", "point", az=110, el=40, auto=True)  # the next auto point keeps it
    assert wait_for(lambda: p.state["target"] == [113.0, 30.0])
    gs.send_command("trk", "point", az=50, el=10)  # a manual point is where you said
    assert wait_for(lambda: p.state["target"] == [50.0, 10.0])
