"""Milestones service: famous altitudes and speeds, once per flight."""

from helios_gs.core.messages import Message  # noqa: F401
from helios_gs.services.milestones import DEFAULT_MILESTONES
from tests.conftest import wait_for


def station(make_station, **opts):
    gs = make_station([{"name": "ms", "type": "milestones", **opts}])
    sub = gs.bus.subscribe("event.milestone")
    gs.start()
    return gs, gs.plugin("ms"), sub


def vehicle(gs, v, **st):
    gs.bus.publish(f"vehicle.{v}", {"phase": "coast", **st}, source="flight")


def test_defaults_are_sorted_and_sane():
    alts = [m.value for m in DEFAULT_MILESTONES if m.kind == "alt"]
    assert alts == sorted(alts) and alts[0] > 0
    assert all(m.short and m.label and m.note for m in DEFAULT_MILESTONES)


def test_fires_once_per_milestone_for_the_first_stage(make_station):
    gs, ms, sub = station(make_station)
    vehicle(gs, "sustainer", alt_agl=9_000.0, speed=300.0, vvel=290.0)
    assert wait_for(lambda: len(ms.passed) == 4, timeout=3)  # Burj, Whitney, Everest + airliner speed
    vehicle(gs, "booster", alt_agl=9_100.0, speed=310.0, vvel=300.0)  # already passed: nothing new
    vehicle(gs, "sustainer", alt_agl=9_500.0, speed=320.0, vvel=300.0)
    assert wait_for(lambda: len(sub.drain()) >= 0) and len(ms.passed) == 4
    labels = {e["label"] for e in ms.passed.values()}
    assert "Higher than Mt. Everest" in labels and "Faster than an airliner" in labels
    assert all(e["vehicle"] == "sustainer" for e in ms.passed.values())


def test_ignores_pad_stale_and_falling(make_station):
    gs, ms, _ = station(make_station)
    vehicle(gs, "sustainer", alt_agl=5000.0, phase="pad")
    vehicle(gs, "sustainer", alt_agl=5000.0, stale=["alt_agl"])
    vehicle(gs, "sustainer", speed=400.0, vvel=-50.0)  # fast but falling
    vehicle(gs, "other", alt_agl=30_000.0)  # not a configured vehicle
    gs.bus.publish("vehicle.sustainer", "garbage", source="x")
    assert wait_for(lambda: ms.status.state.value == "ok", timeout=2)
    import time

    time.sleep(0.3)
    assert ms.passed == {}


def test_recycle_and_reset_command_rearm(make_station):
    gs, ms, _ = station(make_station, milestones=[{"value": 100, "label": "Hundred", "short": "100"}])
    vehicle(gs, "sustainer", alt_agl=150.0)
    assert wait_for(lambda: len(ms.passed) == 1, timeout=2)
    gs.bus.publish("mission.flight", {"mode": "idle", "events": []}, source="flight")
    assert wait_for(lambda: ms.passed == {}, timeout=2)
    vehicle(gs, "sustainer", alt_agl=150.0)
    assert wait_for(lambda: len(ms.passed) == 1, timeout=2)
    gs.send_command("ms", "reset")
    assert wait_for(lambda: ms.passed == {}, timeout=2)


def test_overlay_collects_milestones(make_station):
    from tests.test_streaming import free_port

    gs = make_station([{"name": "ms", "type": "milestones"},
                       {"name": "overlay", "type": "overlay", "port": free_port()}])
    gs.start()
    ov = gs.plugin("overlay")
    assert len(ov.site()["milestones"]) == len(DEFAULT_MILESTONES)
    vehicle(gs, "sustainer", alt_agl=5000.0)
    assert wait_for(lambda: len(getattr(ov, "milestones", [])) == 2, timeout=3)
    import json

    assert len(json.loads(ov.state_json())["milestones"]) == 2
    gs.bus.publish("mission.flight", {"mode": "idle", "events": []}, source="flight")
    assert wait_for(lambda: ov.milestones == [], timeout=2)
