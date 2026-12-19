"""Announcer: spoken lines for the countdown, flight events and milestones."""

import sys
import time

from helios_gs.services.announcer import (
    Line,
    LineQueue,
    countdown_energy,
    engine_command,
    pick_voice,
    plain,
    render_command,
    say_markup,
    spoken_alt,
    spoken_speed,
    ssml_markup,
    words,
)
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
    assert ann.spoken == ["Sustainer apogee! seventy-nine thousand nine hundred feet!",
                          "Stage separation confirmed!"]
    msgs = caps.drain()
    assert [m.data["text"] for m in msgs] == ann.spoken and msgs[0].data["kind"] == "event"


def test_milestones_and_vehicle_filter(make_station):
    gs, ann, _ = station(make_station, vehicles=["sustainer"])
    for v, label in (("sustainer", "Higher than Mt. Everest"), ("booster", "Airliner cruising altitude")):
        gs.bus.publish("event.milestone", {"vehicle": v, "label": label}, source="m")
    gs.bus.publish("event.flight", {"event": "landing", "vehicle": "booster"}, source="flight")
    assert wait_for(lambda: len(ann.spoken) >= 2, timeout=3)
    time.sleep(0.2)
    assert ann.spoken == ["Sustainer is now higher than Mt. Everest!",
                          "Booster passes Airliner cruising altitude!"]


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
    assert wait_for(lambda: ann.spoken[-1].startswith("And liftoff!"), timeout=3)
    mission(gs, "idle", None)  # recycled: events can be said again next flight
    gs.bus.publish("event.flight", {"event": "liftoff", "vehicle": "sustainer"}, source="flight")
    assert wait_for(lambda: sum(s.startswith("And liftoff!") for s in ann.spoken) == 2, timeout=3)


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
    assert ann.spoken == ["And liftoff! We have liftoff of Helios!", "Sustainer signal lost.",
                          "Sustainer signal back."]
    gs.bus.publish("event.flight", {"event": "landing", "vehicle": "sustainer"}, source="flight")
    gs.bus.publish("vehicle.sustainer", stale, source="flight")  # landed: radios off is normal
    time.sleep(0.3)
    assert ann.spoken[-1] == "Sustainer has landed. Welcome home!"


def test_link_alert_waits_for_the_grace_period(make_station):
    gs, ann, _ = station(make_station)
    ann._flying.add("booster")
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=100.0)
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=101.5)
    assert ann.spoken == []
    ann._on_vehicle("booster", {"alt_agl": 1.0, "stale": ["alt_agl"]}, now=102.1)
    assert ann.spoken == ["Booster signal lost."]


def test_render_commands():
    say = render_command("say", "hi", "/x/1.wav", voice="Samantha")
    assert say[:3] == ["say", "-v", "Samantha"] and say[-3:] == ["-o", "/x/1.wav", "hi"]
    assert "--file-format=WAVE" in say
    assert render_command("espeak-ng", "hi", "/x/1.wav")[-3:] == ["-w", "/x/1.wav", "hi"]
    ps = render_command("powershell", "it's go", "C:/x/1.wav")
    assert "SetOutputToWaveFile('C:/x/1.wav')" in ps[-1] and "it''s go" in ps[-1]
    tts = ["tts", "{text}", "{file}"]
    assert render_command("command", "hi", "f.wav", custom=tts) == ["tts", "hi", "f.wav"]
    assert render_command("command", "hi", "f.wav", custom=["tts", "{text}"]) is None  # can't write a file
    assert render_command("none", "hi", "f.wav") is None


#: Writes 0.1 s of silence as a WAV to argv[1] (stands in for say -o / espeak -w).
WAV_WRITER = ("import sys, wave; w = wave.open(sys.argv[1], 'wb'); w.setnchannels(1); "
              "w.setsampwidth(2); w.setframerate(8000); w.writeframes(bytes(1600)); w.close()")


def test_voice_on_the_stream_through_the_overlay(make_station):
    import urllib.error
    import urllib.request

    port = free_port()
    gs = make_station([
        {"name": "ann", "type": "announcer", "engine": "command", "output": "stream",
         "render": [sys.executable, "-c", WAV_WRITER, "{file}", "{text}"]},
        {"name": "overlay", "type": "overlay", "port": port}])
    audio = gs.bus.subscribe("event.announce_audio")
    gs.start()
    ann, ov = gs.plugin("ann"), gs.plugin("overlay")
    assert ann.streams and not ann.speakers and "stream" in ann.status.detail
    gs.send_command("ann", "say", text="Liftoff!")
    assert wait_for(lambda: '"url": "/audio/1.wav"' in ov.state_json(), timeout=5)
    msg = audio.drain()[0].data
    assert msg["text"] == "Liftoff!" and msg["file"].endswith("announcer/0001.wav")
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/audio/1.wav", timeout=3) as r:
        assert r.headers["Content-Type"] == "audio/wav" and r.read(4) == b"RIFF"
    for bad in ("2", "..%2F..%2Fmanifest"):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/audio/{bad}.wav", timeout=3)
            raise AssertionError(bad)
        except urllib.error.HTTPError as e:
            assert e.code == 404
    gs.send_command("ann", "mute")
    gs.send_command("ann", "say", text="quiet")
    assert wait_for(lambda: ann.spoken[-1] == "quiet", timeout=3)
    time.sleep(0.3)
    assert ann.status.counters.get("stream_lines") == 1  # muted: caption only


def test_real_voices_are_silent_in_tests(make_station):
    gs, ann, _ = station(make_station, engine="auto")
    assert not ann.voiced and ann.status.detail == "captions only"


def test_delivery_markup():
    line = "And | *liftoff*! | We have liftoff of Helios!"
    assert plain(line) == "And liftoff! We have liftoff of Helios!"
    hot = say_markup(line, 1.0)
    assert hot.startswith("[[rate +45]] [[pbas +3]]")
    assert "[[pbas +7]] [[emph +]] liftoff [[emph -]] [[pbas -7]]" in hot and "[[slnc 280]]" in hot
    assert say_markup("Disk almost full.", 0.0) == "Disk almost full."  # calm: untouched
    assert say_markup("*two*", 2.0).count("[[pbas +11]]") == 1
    ssml = ssml_markup("Fish & *chips* | now", 1.0)
    assert ssml.startswith("<speak") and "&amp;" in ssml and '<break time="280ms"/>' in ssml
    assert '<emphasis level="strong"><prosody pitch="+35%">chips</prosody></emphasis>' in ssml
    say = engine_command("say", "*go*", energy=0.5)
    assert say[0] == "say" and "[[emph +]] go" in say[-1]
    esp = engine_command("espeak-ng", "*go*", energy=0.5)
    assert esp[-2] == "-m" and esp[-1].startswith("<speak")
    assert engine_command("command", "*go* | now", custom=["x", "{text}"]) == ["x", "go now"]
    ps = render_command("powershell", "*go*", "C:/a.wav", energy=1.0)
    assert "SpeakSsml(" in ps[-1] and "SetOutputToWaveFile('C:/a.wav')" in ps[-1]
    assert countdown_energy(10) < countdown_energy(3) < countdown_energy(1) <= 1.0
    assert countdown_energy(600) < countdown_energy(10)


def test_pick_voice():
    voices = [("Karen", "en_AU"), ("Lee (Premium)", "en_AU"), ("Samantha", "en_US"),
              ("Bubbles", "en_US"), ("Moira", "en_IE")]
    assert pick_voice("en_AU", voices) == "Lee (Premium)"  # premium first
    assert pick_voice("en-ie", voices) == "Moira"
    assert pick_voice("Karen", voices) == "Karen"
    assert pick_voice("en_NZ", voices) == ""  # none installed: default voice
    assert pick_voice("", voices) == ""
    assert pick_voice("Some Voice", voices) == "Some Voice"  # unlisted name: let the engine try


def test_voice_and_excitement_commands(make_station, tmp_path):
    out = tmp_path / "argv.txt"
    echo = ["sh", "-c", f'echo "$0" >> {out}', "{text}"]
    gs, ann, _ = station(make_station, engine="command", command=echo)
    st = gs.bus.subscribe("announcer.ann")
    ann.voices = [("Karen", "en_AU"), ("Moira", "en_IE")]
    gs.send_command("ann", "set_voice", voice="en_IE")
    gs.send_command("ann", "set_excitement", value=5)
    assert wait_for(lambda: ann.voice == "Moira" and ann.excitement == 2.0, timeout=3)
    gs.send_command("ann", "voices")
    assert wait_for(lambda: any(m.data.get("voice") == "Moira" and m.data.get("voices")
                                for m in st.drain()), timeout=3)
    gs.send_command("ann", "test")
    assert wait_for(lambda: out.exists() and "Stand by for liftoff!" in out.read_text(), timeout=3)


def test_line_queue_priority_and_freshness():
    q = LineQueue(maxsize=3)
    q.put(Line(100.0, "milestone", "faster than a bullet", 0.7, 30, 3.0))
    q.put(Line(100.5, "event", "separation", 0.8, 90, 5.0))
    q.put(Line(100.6, "manual", "hello", 0.5, 65, 15.0))
    line, waiting = q.get(timeout=0, now=101.0)
    assert line.text == "separation" and waiting == 2  # most important first
    line, waiting = q.get(timeout=0, now=101.1)
    assert line.text == "hello"
    line, waiting = q.get(timeout=0, now=104.0)  # the milestone went stale: dropped, not said late
    assert line is None and q.dropped == 1
    for i in range(4):  # full: the least important, oldest goes
        q.put(Line(200.0 + i, "manual", f"m{i}", 0.5, 65 if i else 10, 15.0))
    assert [x.text for x in q.items] == ["m1", "m2", "m3"] and q.dropped == 2
    assert say_markup("go", 0.0, rush=True) == "[[rate +50]] go"


def test_stack_is_one_rocket_until_separation(make_station):
    gs, ann, _ = station(make_station)
    pub = gs.bus.publish
    for v in ("sustainer", "booster"):
        pub("event.flight", {"event": "liftoff", "vehicle": v}, source="flight")
    for v in ("booster", "sustainer"):
        pub("event.milestone", {"vehicle": v, "label": "Faster than an airliner"}, source="m")
        pub("event.flight", {"event": "burnout", "vehicle": v}, source="flight")
    pub("event.flight", {"event": "separation", "vehicle": "booster"}, source="flight")
    for v in ("booster", "sustainer"):
        pub("event.milestone", {"vehicle": v, "label": "Higher than Mt. Everest"}, source="m")
    assert wait_for(lambda: len(ann.spoken) >= 6, timeout=3)
    time.sleep(0.2)
    assert ann.spoken == ["And liftoff! We have liftoff of Helios!",
                          "Helios is now faster than an airliner!", "Helios burnout.",
                          "Stage separation confirmed!", "Booster is now higher than Mt. Everest!",
                          "Sustainer is now higher than Mt. Everest!"]


def test_stream_voice_does_not_wait_for_the_speakers(make_station, tmp_path):
    gs = make_station([{"name": "ann", "type": "announcer", "engine": "command", "output": "both",
                        "command": ["sh", "-c", "sleep 3", "{text}"],
                        "render": [sys.executable, "-c", WAV_WRITER, "{file}", "{text}"]}])
    audio = gs.bus.subscribe("event.announce_audio")
    gs.start()
    for text in ("one", "two", "three"):
        gs.send_command("ann", "say", text=text)
    t0 = time.monotonic()
    got = []
    assert wait_for(lambda: (got.extend(m.data for m in audio.drain()), len(got) == 3)[1], timeout=5)
    assert time.monotonic() - t0 < 2.5  # all rendered while the speakers still say "one"
    assert [g["text"] for g in got] == ["one", "two", "three"] and got[0]["priority"] == 65


def test_recycle_flushes_the_voice(make_station):
    port = free_port()
    gs = make_station([{"name": "ann", "type": "announcer", "engine": "command", "output": "both",
                        "command": ["sh", "-c", "sleep 5", "{text}"],
                        "render": [sys.executable, "-c", WAV_WRITER, "{file}", "{text}"]},
                       {"name": "overlay", "type": "overlay", "port": port}])
    flush = gs.bus.subscribe("event.announce_flush")
    gs.start()
    ann, ov = gs.plugin("ann"), gs.plugin("overlay")
    mission(gs, "flight", 1.0, events=[{"event": "liftoff"}])
    for text in ("one", "two", "three"):
        gs.send_command("ann", "say", text=text)
    assert wait_for(lambda: ann._proc is not None and '"/audio/3.wav"' in ov.state_json(), timeout=5)
    assert len(ann.q) == 2  # "one" is being said; two waiting
    mission(gs, "idle", None)  # recycled (sim restart / jump / scrub)
    assert wait_for(lambda: ann._proc is None and len(ann.q) == 0, timeout=3)
    assert ann.status.counters["flushed"] == 3 and flush.drain()
    st = ov.state_json()
    assert '"audio": []' in st and '"audio_flush": ' in st
    old = {"id": 99, "file": "/nope.wav", "t_wall": time.time() - 60}
    gs.bus.publish("event.announce_audio", old, source="x")  # rendered before the flush: ignored
    time.sleep(0.2)
    assert '"audio": []' in ov.state_json()
