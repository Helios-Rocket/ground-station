"""Announcer: spoken lines for the countdown, flight events and milestones."""

import time

from helios_gs.services.announcer import engine_command, spoken_alt, spoken_speed, words
from tests.conftest import wait_for
from tests.test_streaming import free_port


def station(make_station, **opts):
    gs = make_station([{"name": "ann", "type": "announcer", "engine": "none", **opts}])
    caps = gs.bus.subscribe("event.announce")
    gs.start()
    return gs, gs.plugin("ann"), caps


def mission(gs, mode, t_plus, events=()):
    gs.bus.publish("mission.flight", {"mode": mode, "t_plus": t_plus, "events": list(events)},
                   source="flight")


def test_words_and_phrases():
    assert words(0) == "zero" and words(17) == "seventeen" and words(42) == "forty-two"
    assert words(79_969) == "seventy-nine thousand nine hundred sixty-nine"
    assert words(100_000) == "one hundred thousand"
    assert spoken_alt(24_350, "imperial") == "seventy-nine thousand nine hundred feet"
    assert spoken_alt(1234, "metric") == "one thousand two hundred thirty metres"
    assert spoken_alt(None, "imperial") == "altitude unknown"
    assert spoken_speed(100, "imperial") == "two hundred twenty miles per hour"


def test_engine_commands():
    assert engine_command("none", "hi") is None
    say = engine_command("say", "hi", voice="Samantha", rate=190)
    assert say == ["say", "-v", "Samantha", "-r", "190", "hi"]
    assert engine_command("espeak", "hi")[-1] == "hi"
    ps = engine_command("powershell", "it's go")
    assert ps[0] == "powershell" and "it''s go" in ps[-1]
    assert engine_command("command", "hi", custom=["piper", "--text", "{text}"]) == ["piper", "--text", "hi"]
    assert engine_command("command", "hi") is None


def test_speaks_events_once_with_units(make_station):
    gs, ann, caps = station(make_station)
    ev = {"event": "apogee", "vehicle": "sustainer", "label": "Apogee", "alt_agl": 24_350}
    gs.bus.publish("event.flight", ev, source="flight")
    gs.bus.publish("event.flight", ev, source="flight")  # duplicate: once only
    gs.bus.publish("event.flight", {"event": "separation", "vehicle": "booster"}, source="flight")
    gs.bus.publish("event.flight", {"event": "separation", "vehicle": "sustainer"}, source="flight")
    gs.bus.publish("event.flight", {"event": "unknown_thing", "vehicle": "booster"}, source="flight")
    assert wait_for(lambda: len(ann.spoken) >= 2, timeout=3)
    time.sleep(0.2)
    assert ann.spoken == ["Sustainer apogee, seventy-nine thousand nine hundred feet.",
                          "Stage separation confirmed."]
    msgs = caps.drain()
    assert [m.data["text"] for m in msgs] == ann.spoken and msgs[0].data["kind"] == "event"


def test_milestones_and_vehicle_filter(make_station):
    gs, ann, _ = station(make_station, vehicles=["sustainer"])
    for v, label in (("sustainer", "Higher than Mt. Everest"), ("booster", "Airliner cruising altitude")):
        gs.bus.publish("event.milestone", {"vehicle": v, "label": label}, source="m")
    gs.bus.publish("event.flight", {"event": "landing", "vehicle": "booster"}, source="flight")
    assert wait_for(lambda: len(ann.spoken) >= 2, timeout=3)
    time.sleep(0.2)
    assert ann.spoken == ["Sustainer is now higher than Mt. Everest.",
                          "Booster passes Airliner cruising altitude."]


def test_countdown_calls_holds_and_recycle(make_station):
    gs, ann, _ = station(make_station, lead_s=0.0)
    for t in (-12.0, -10.5, -9.9, -9.0, -8.5):
        mission(gs, "countdown", t)
    mission(gs, "hold", -8.5)
    mission(gs, "countdown", -8.5)
    for t in (-7.95, -3.0):  # a jump skips nothing: every call it crossed is said
        mission(gs, "countdown", t)
    assert wait_for(lambda: len(ann.spoken) >= 10, timeout=3)
    time.sleep(0.2)
    assert ann.spoken == ["T minus ten.", "nine", "Hold, hold, hold.", "Count resumed.",
                          "eight", "seven", "six", "five", "four", "three"]
    gs.bus.publish("event.flight", {"event": "liftoff", "vehicle": "sustainer"}, source="flight")
    assert wait_for(lambda: ann.spoken[-1].startswith("Liftoff!"), timeout=3)
    mission(gs, "idle", None)  # recycled: events can be said again next flight
    gs.bus.publish("event.flight", {"event": "liftoff", "vehicle": "sustainer"}, source="flight")
    assert wait_for(lambda: sum(s.startswith("Liftoff!") for s in ann.spoken) == 2, timeout=3)


def test_commands_and_overlay_caption(make_station):
    gs = make_station([
        {"name": "ann", "type": "announcer", "engine": "none"},
        {"name": "ov", "type": "overlay", "port": free_port()},
    ])
    gs.start()
    ann, ov = gs.plugin("ann"), gs.plugin("ov")
    gs.bus.publish("cmd.ann", {"cmd": "say", "text": "Range is green."}, source="ui")
    gs.bus.publish("cmd.ann", {"cmd": "mute"}, source="ui")
    assert wait_for(lambda: ann.muted and ann.spoken == ["Range is green."], timeout=3)
    assert wait_for(lambda: (getattr(ov, "caption", None) or {}).get("text") == "Range is green.", timeout=3)
    assert '"caption": {"text": "Range is green."' in ov.state_json()


def test_voice_runs_the_engine_in_order(make_station, tmp_path):
    out = tmp_path / "spoken.txt"
    gs, ann, _ = station(make_station, engine="command",
                         command=["sh", "-c", f'echo "$0" >> {out}', "{text}"])
    assert ann.voiced
    for text in ("one", "two", "three"):
        gs.bus.publish("cmd.ann", {"cmd": "say", "text": text}, source="ui")
    assert wait_for(lambda: out.exists() and out.read_text().split() == ["one", "two", "three"], timeout=5)
    gs.bus.publish("cmd.ann", {"cmd": "mute"}, source="ui")
    gs.bus.publish("cmd.ann", {"cmd": "say", "text": "four"}, source="ui")
    assert wait_for(lambda: ann.spoken[-1] == "four", timeout=3)
    time.sleep(0.4)
    assert out.read_text().split() == ["one", "two", "three"]  # muted: captions only


def test_link_alerts_in_flight_only(make_station):
    gs, ann, _ = station(make_station, link_lost_s=0.0)
    stale = {"phase": "coast", "alt_agl": 900.0, "stale": ["alt_agl"]}
    gs.bus.publish("vehicle.sustainer", stale, source="flight")  # not flying yet: nothing
    gs.bus.publish("event.flight", {"event": "liftoff", "vehicle": "sustainer"}, source="flight")
    gs.bus.publish("vehicle.sustainer", {"phase": "boost", "alt_agl": 100.0, "stale": []}, source="flight")
    gs.bus.publish("vehicle.sustainer", stale, source="flight")
    gs.bus.publish("vehicle.sustainer", stale, source="flight")  # said once
    gs.bus.publish("vehicle.sustainer", {"phase": "coast", "alt_agl": 1500.0, "stale": []}, source="flight")
    assert wait_for(lambda: ann.spoken[-1:] == ["Sustainer signal back."], timeout=3)
    assert ann.spoken == ["Liftoff! Liftoff of Helios.", "Sustainer signal lost.", "Sustainer signal back."]
    gs.bus.publish("event.flight", {"event": "landing", "vehicle": "sustainer"}, source="flight")
    gs.bus.publish("vehicle.sustainer", stale, source="flight")  # landed: radios off is normal
    time.sleep(0.3)
    assert ann.spoken[-1] == "Sustainer has landed."


def test_link_alert_waits_for_the_grace_period(make_station):
    gs, ann, _ = station(make_station)
    ann._flying.add("booster")
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=100.0)
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=101.5)
    assert ann.spoken == []
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=102.1)
    assert ann.spoken == ["Booster signal lost."]
