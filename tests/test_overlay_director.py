"""Broadcast overlay: director (cameras, layout, theme, messages), auto-director, tiles, branding."""

import json
import time
import urllib.error
import urllib.request

import pytest

from tests.conftest import wait_for
from tests.test_streaming import free_port

CAMS = [
    {"name": "sus_cam", "type": "video", "device": "sim", "width": 64, "height": 36, "fps": 10,
     "record": False, "vehicle": "sustainer"},
    {"name": "boo_cam", "type": "video", "device": "sim", "width": 64, "height": 36, "fps": 10,
     "record": False, "vehicle": "booster"},
]


@pytest.fixture
def overlay(make_station, tmp_path):
    def make(**opts):
        port = free_port()
        gs = make_station(CAMS + [{"name": "overlay", "type": "overlay", "port": port, "push_hz": 20,
                                   "maps_dir": str(tmp_path / "nomaps"), **opts}])
        gs.start()
        ov = gs.plugin("overlay")
        assert ov.wait_ready()
        return gs, ov, f"http://127.0.0.1:{port}"
    return make


def get_json(url):
    return json.loads(urllib.request.urlopen(url).read())


def test_director_defaults_and_state(overlay):
    gs, ov, base = overlay()
    d = get_json(base + "/api/director")
    assert d["program"] == "sus_cam" and d["pip"] == "boo_cam"  # first camera, then the other
    assert d["theme"] == "orbit" and d["layout"] == "pip" and d["auto"] is True
    assert {c["name"] for c in d["cameras"]} == {"sus_cam", "boo_cam", "scene:map", "scene:3d"}
    assert {c["mount"] for c in d["cameras"] if c["name"].startswith("scene:")} == {"scene"}
    assert all(d["show"].values())
    st = get_json(base + "/api/state")
    assert st["director"]["program"] == "sus_cam"
    assert st["site"]["map"] is None and "mission_name" in st["site"]
    assert ov.resolve_camera("@booster") == "boo_cam" and ov.resolve_camera("@nope") is None
    assert ov.resolve_camera("sus_cam") == "sus_cam" and ov.resolve_camera("ghost") is None


def test_director_commands(overlay):
    gs, ov, base = overlay()

    def d():
        return get_json(base + "/api/director")

    gs.send_command("overlay", "set_program", camera="@booster")
    assert wait_for(lambda: d()["program"] == "boo_cam")
    assert d()["auto"] is False  # manual choice stops the automatic director
    gs.send_command("overlay", "set_pip", camera="sus_cam")
    gs.send_command("overlay", "set_layout", layout="split")
    gs.send_command("overlay", "set_theme", theme="hud")
    gs.send_command("overlay", "set_units", units="metric")
    gs.send_command("overlay", "show", element="map", on=False)
    gs.send_command("overlay", "message", text="Recovery team rolling", sub="Booster under main", seconds=30)
    assert wait_for(lambda: d()["theme"] == "hud" and d()["layout"] == "split" and d()["units"] == "metric"
                    and d()["show"]["map"] is False and (d()["message"] or {}).get("text"))
    assert d()["pip"] == "sus_cam" and d()["message"]["sub"] == "Booster under main"
    gs.send_command("overlay", "swap")
    assert wait_for(lambda: d()["program"] == "sus_cam" and d()["pip"] == "boo_cam")
    gs.send_command("overlay", "clear_message")
    gs.send_command("overlay", "auto", on=True)
    assert wait_for(lambda: d()["message"] is None and d()["auto"] is True)
    # Invalid values are rejected (logged), state unchanged.
    for bad in ({"cmd": "set_theme", "theme": "comic-sans"}, {"cmd": "set_layout", "layout": "x"},
                {"cmd": "show", "element": "nope"}, {"cmd": "set_program", "camera": "ghost"}):
        gs.send_command("overlay", bad.pop("cmd"), **bad)
    time.sleep(0.3)
    assert d()["theme"] == "hud" and d()["layout"] == "split" and d()["program"] == "sus_cam"


def test_message_expires(overlay):
    gs, ov, base = overlay()
    gs.send_command("overlay", "message", text="hi", seconds=0.3)
    assert wait_for(lambda: (ov.director_state()["message"] or {}).get("text") == "hi")
    assert wait_for(lambda: ov.director_state()["message"] is None, timeout=3)


def flight_event(gs, event, vehicle):
    gs.bus.publish("event.flight", {"event": event, "vehicle": vehicle, "label": event, "t_plus": 1.0},
                   source="flight")


def test_auto_director_follows_events(overlay):
    gs, ov, base = overlay()
    gs.send_command("overlay", "set_program", camera="sus_cam", manual=False)
    assert wait_for(lambda: (ov.director_state()["last_cut"] or {}).get("why") == "manual")
    assert ov.director_state()["auto"] is True  # manual=False keeps the automatic director on
    flight_event(gs, "liftoff", "booster")
    assert wait_for(lambda: ov.director_state()["program"] == "boo_cam")
    assert ov.director_state()["pip"] == "sus_cam"
    flight_event(gs, "separation", "sustainer")
    assert wait_for(lambda: ov.director_state()["program"] == "sus_cam")
    assert "separation" in ov.director_state()["last_cut"]["why"]


def test_auto_director_hold_then_revert(overlay):
    rules = [{"event": "main", "vehicle": "booster", "program": "@booster", "hold_s": 0.4,
              "then": "@sustainer"}]
    gs, ov, base = overlay(director_rules=rules)
    flight_event(gs, "main", "sustainer")  # wrong vehicle: ignored
    time.sleep(0.2)
    assert ov.director_state()["program"] == "sus_cam"
    flight_event(gs, "main", "booster")
    assert wait_for(lambda: ov.director_state()["program"] == "boo_cam")
    assert wait_for(lambda: ov.director_state()["program"] == "sus_cam", timeout=3)


def test_auto_director_off_ignores_events(overlay):
    gs, ov, base = overlay(auto_director=False)
    flight_event(gs, "liftoff", "booster")
    time.sleep(0.3)
    assert ov.director_state()["program"] == "sus_cam" and ov.count  # unchanged


def test_tiles_logo_and_static_safety(overlay, tmp_path, qapp):
    from tests.conftest import make_mbtiles

    maps = tmp_path / "maps"
    maps.mkdir()
    make_mbtiles(maps / "far-usgs_imagery.mbtiles", "#123456", zooms=range(10, 12), radius=0)
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    gs, ov, base = overlay(maps_dir=str(maps))
    gs.config.station.logo = logo
    from helios_gs.maps.tiles import lonlat_to_tile

    x, y = lonlat_to_tile(-117.807167, 35.353333, 11)
    r = urllib.request.urlopen(f"{base}/tiles/11/{x}/{y}")
    assert r.headers["Content-Type"] == "image/png" and r.read()[:4] == b"\x89PNG"
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"{base}/tiles/11/0/0")
    assert e.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(f"{base}/tiles/a/b/c")
    assert e.value.code == 400
    assert get_json(base + "/api/state")["site"]["map"]["maxzoom"] == 11
    assert urllib.request.urlopen(base + "/brand/logo").read().startswith(b"\x89PNG")
    for bad in ("..%2F..%2Fpyproject.toml", "nope.js", "%2E%2E%2Foverlay.py"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{base}/static/{bad}")
        assert e.value.code == 404


def test_custom_web_dir_overrides_files(overlay, tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "overlay.css").write_text("body{color:hotpink}")
    gs, ov, base = overlay(web_dir=str(web))
    assert b"hotpink" in urllib.request.urlopen(base + "/static/overlay.css").read()
    assert b"function" in urllib.request.urlopen(base + "/static/overlay.js").read()  # built-in fallback


def test_director_published_on_bus(overlay):
    gs, ov, base = overlay()
    sub = gs.bus.subscribe("director.*")
    gs.send_command("overlay", "set_theme", theme="minimal")
    assert wait_for(lambda: any(m.data["theme"] == "minimal" for m in sub.drain()), timeout=3)


def test_state_json_is_cheap_and_shared(overlay, tmp_path, qapp):
    from tests.conftest import make_mbtiles

    maps = tmp_path / "maps2"
    maps.mkdir()
    make_mbtiles(maps / "far-usgs_imagery.mbtiles", "#123456", zooms=range(8, 13), radius=3)
    gs, ov, base = overlay(maps_dir=str(maps))
    ov.state_json()
    t0 = time.perf_counter()
    for _ in range(50):
        ov.state_json()
    ms = (time.perf_counter() - t0) / 50 * 1000
    assert ms < 3, f"state_json {ms:.2f} ms"
    a = ov.state_json(max_age_s=10)
    assert ov.state_json(max_age_s=10) is a  # reused while fresh
    assert json.loads(a)["site"]["map"]["maxzoom"] == 12


def test_scenes_are_optional_cameras(overlay):
    gs, ov, base = overlay(scenes=[])
    assert [c["name"] for c in ov.cameras()] == ["sus_cam", "boo_cam"]
    gs2, ov2, _ = overlay(scenes=["3d", "bogus"])
    assert [c["name"] for c in ov2.cameras()][-1] == "scene:3d" and len(ov2.cameras()) == 3
    gs2.send_command("overlay", "set_program", camera="scene:3d")
    assert wait_for(lambda: ov2.director_state()["program"] == "scene:3d")


def test_sustainer_apogee_shows_the_3d_scene_then_returns(overlay):
    gs, ov, base = overlay()
    rules = ov.opts.director_rules
    rule = next(r for r in rules if r.event == "apogee" and r.vehicle == "sustainer")
    assert rule.program.startswith("scene:3d") and rule.hold_s
    flight_event(gs, "apogee", "sustainer")
    assert wait_for(lambda: ov.director_state()["program"] == "scene:3d")
    assert ov.director_state()["pip"] == "sus_cam"


def test_tracks_api_keeps_the_flight_path(overlay):
    gs, ov, base = overlay()
    for i in range(5):
        gs.bus.publish("vehicle.sustainer", {"phase": "boost", "lat": 35.0 + i * 0.001, "lon": -117.0,
                                             "alt_agl": 100.0 * i}, source="flight")
    gs.bus.publish("vehicle.sustainer", {"phase": "pad", "lat": 35.5, "lon": -117.0}, source="flight")
    assert wait_for(lambda: len(get_json(base + "/api/tracks").get("sustainer", [])) == 5)
    assert get_json(base + "/api/tracks")["sustainer"][-1] == [-117.0, 35.004, 400.0]
    gs.bus.publish("mission.flight", {"mode": "idle", "events": []}, source="flight")
    assert wait_for(lambda: get_json(base + "/api/tracks") == {})


def test_look_presets_keys_and_validation(overlay):
    from helios_gs.sinks.overlay import LOOK_PRESETS, LOOKS

    gs, ov, base = overlay(look={"preset": "retro_crt", "tint": "amber", "font": "comic"})
    d = ov.director_state()
    # Preset from config, explicit key on top, bad value falls back to the default.
    assert d["look"]["finish"] == "crt" and d["look"]["tint"] == "amber" and d["look"]["font"] == "clean"
    assert d["looks"] == {k: list(v) for k, v in LOOKS.items()}
    assert set(d["look_presets"]) == set(LOOK_PRESETS)
    gs.send_command("overlay", "set_look", preset="original")
    assert wait_for(lambda: ov.director_state()["look"] == {k: v[0] for k, v in LOOKS.items()})
    gs.send_command("overlay", "set_look", key="readout", value="odometer")
    gs.send_command("overlay", "set_look", look={"gauge": "dial", "finish": "hardware"})
    assert wait_for(lambda: ov.director_state()["look"]["finish"] == "hardware")
    look = ov.director_state()["look"]
    assert look["readout"] == "odometer" and look["gauge"] == "dial"
    for bad in ({"key": "font", "value": "papyrus"}, {"key": "nope", "value": "x"}, {"preset": "vaporwave"},
                {"look": {"finish": "hardware", "tint": "pink"}}):  # all-or-nothing
        gs.send_command("overlay", "set_look", **bad)
    time.sleep(0.3)
    assert ov.director_state()["look"] == look
    assert get_json(base + "/api/director")["look"] == look


def test_bundled_fonts_are_served(overlay):
    gs, ov, base = overlay()
    r = urllib.request.urlopen(base + "/static/fonts/VT323-Regular.ttf")
    assert r.status == 200 and len(r.read()) > 10_000
    for bad in ("..%2Foverlay.css", "OFL-vt323.txt", "nope.ttf"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/static/fonts/" + bad)
