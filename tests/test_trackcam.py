"""Simulated ground tracking camera, and ground cameras in the broadcast director."""

import numpy as np
import pytest

from helios_gs.sim import flight as F
from helios_gs.sim.rocketcam import World, procedural_ground
from helios_gs.sim.trackcam import TrackCam, TrackCamCapture, az_el, direction
from tests.conftest import wait_for
from tests.test_overlay_director import CAMS, flight_event, overlay  # noqa: F401 - fixture


@pytest.fixture(scope="module")
def profiles():
    return {s: F.FlightProfile(stage=s, start=0.0, preset="far80k") for s in ("sustainer", "booster")}


@pytest.fixture(scope="module")
def world():
    w = World(None)
    assert len(w.mosaics) == 1 and w.mosaics[0].img.shape == procedural_ground().img.shape
    return w


def fly(cam, profiles, t_from, t_to, fps=30.0):
    """Render at ``fps`` from liftoff+t_from to liftoff+t_to; returns the last frame."""
    pad = profiles["sustainer"].pad_s
    t, img = pad + t_from, None
    while t < pad + t_to:
        t = min(pad + t_to, t + 1 / fps)
        img = cam.render(profiles, t)
    return img


def test_direction_and_az_el_roundtrip():
    for az, el in ((0, 0), (90, 10), (225, 45), (359, 80)):
        a, e = az_el(direction(az, el))
        assert a == pytest.approx(az, abs=1e-6) and e == pytest.approx(el, abs=1e-6)


def test_keeps_the_target_framed_through_the_flight(profiles, world):
    cam = TrackCam("sustainer", 320, 180, world=world)
    for t_to in (-2, 1, 3, 8, 20, 60, 120):
        img = fly(cam, profiles, t_to - 3, t_to)
        assert img.shape == (180, 320, 3) and img.dtype == np.uint8
        assert cam.err_deg < cam.fov * 0.35, (t_to, cam.err_deg, cam.fov)  # target near the middle


def test_auto_zoom_tightens_with_range(profiles, world):
    cam = TrackCam("sustainer", 320, 180, world=world)
    fly(cam, profiles, -4, -1)
    near = cam.fov
    fly(cam, profiles, -1, 40)
    assert cam.range_m > 5_000
    assert cam.fov < near
    assert cam.fov >= cam.fov_min - 1e-9


def test_fixed_zoom(profiles, world):
    cam = TrackCam("sustainer", 160, 90, zoom=12.0, world=world)
    fly(cam, profiles, 0, 5)
    assert cam.fov == 12.0


def test_rocket_flame_and_smoke_are_drawn(profiles, world):
    cam = TrackCam("sustainer", 320, 180, world=world)
    burning = fly(cam, profiles, -1, 2).astype(int)
    assert (burning.min(axis=2) > 225).sum() > 20  # white-hot flame/glow and smoke
    cam2 = TrackCam("sustainer", 320, 180, zoom=8.0, world=world)
    on_pad = fly(cam2, profiles, -3, -2).astype(int)
    assert (on_pad.min(axis=2) > 225).sum() < (burning.min(axis=2) > 225).sum()


def test_follows_the_booster_too(profiles, world):
    cam = TrackCam("booster", 160, 90, world=world)
    fly(cam, profiles, 0, 30)
    sus = TrackCam("sustainer", 160, 90, world=world)
    fly(sus, profiles, 0, 30)
    assert cam.range_m < sus.range_m  # the booster is lower and closer


def test_external_aim_from_tracker(profiles, world):
    cam = TrackCam("sustainer", 160, 90, world=world)
    pad = profiles["sustainer"].pad_s
    cam.render(profiles, pad + 5, external=(123.0, 45.0))
    assert (cam.az, cam.el) == (123.0, 45.0)


def test_render_is_fast(profiles, world):
    cam = TrackCam("sustainer", 640, 360, world=world)
    fly(cam, profiles, -1, 10)
    times = []
    pad = profiles["sustainer"].pad_s
    for i in range(20):
        cam.render(profiles, pad + 10 + i / 30)
        times.append(cam.render_ms)
    assert np.median(times) < 30


def test_capture_positions_and_tracker_hook(monkeypatch):
    F.reset_shared_profile(None)
    cap = TrackCamCapture("sim:tracking?stage=sustainer&east=100&north=-50&zoom=5&scale=0.25",
                          160, 90, 1000.0, maps_dir=None)
    assert tuple(cap.cam.pos[:2]) == (100.0, -50.0) and cap.cam.fov == 5.0
    ok, img = cap.read()
    assert ok and img.shape == (90, 160, 3)
    lat0, lon0 = F.FAR_SITE[:2]
    cap = TrackCamCapture("sim:tracking?aim=tracker:trk", 160, 90, 1000.0, maps_dir=None,
                          station=(lat0 - 0.001, lon0), tracker_aim=lambda: (10.0, 20.0))
    assert cap.cam.pos[1] == pytest.approx(-111, abs=2)  # 0.001° south ≈ 111 m
    cap.read()
    assert (cap.cam.az, cap.cam.el) == (10.0, 20.0)
    cap.tracker_aim = lambda: 1 / 0  # a broken tracker: aim yourself
    assert cap.read()[0]


def test_video_plugin_with_tracking_camera(make_station):
    gs = make_station([{"name": "trk", "type": "video", "mount": "ground", "vehicle": "sustainer",
                        "device": "sim:tracking?stage=sustainer&scale=0.25",
                        "width": 160, "height": 90, "fps": 20, "record": False}])
    gs.start()
    assert wait_for(lambda: gs.plugins["trk"].latest is not None, timeout=5)
    assert gs.plugins["trk"].latest.shape == (90, 160, 3)


GROUND = {"name": "trk_cam", "type": "video", "device": "sim", "width": 64, "height": 36, "fps": 10,
          "record": False, "vehicle": "sustainer", "mount": "ground"}


def test_camera_references_with_a_ground_camera(make_station):
    from tests.test_streaming import free_port

    gs = make_station([GROUND] + CAMS + [{"name": "overlay", "type": "overlay", "port": free_port()}])
    gs.start()
    ov = gs.plugin("overlay")
    assert ov.resolve_camera("@sustainer") == "sus_cam"  # onboard wins even though trk_cam is first
    assert ov.resolve_camera("@ground") == "trk_cam"
    assert ov.resolve_camera("@ground:sustainer") == "trk_cam"
    assert ov.resolve_camera("@ground:booster") is None
    assert ov.resolve_camera("@ground:booster|@booster") == "boo_cam"
    assert ov.resolve_camera("nope|sus_cam") == "sus_cam"
    assert ov.resolve_camera("@booster|@sustainer", exclude="boo_cam") == "sus_cam"
    assert {c["name"]: c["mount"] for c in ov.cameras()}["trk_cam"] == "ground"


def test_liftoff_goes_to_the_ground_camera(make_station):
    from tests.test_streaming import free_port

    gs = make_station(CAMS + [GROUND, {"name": "overlay", "type": "overlay", "port": free_port()}])
    gs.start()
    ov = gs.plugin("overlay")
    flight_event(gs, "liftoff", "sustainer")
    assert wait_for(lambda: ov.director_state()["program"] == "trk_cam")
    assert ov.director_state()["pip"] == "boo_cam"
    flight_event(gs, "separation", "sustainer")
    assert wait_for(lambda: ov.director_state()["program"] == "sus_cam")
    assert ov.director_state()["pip"] == "trk_cam"


def test_liftoff_without_a_ground_camera_is_unchanged(overlay):  # noqa: F811
    gs, ov, _ = overlay()
    flight_event(gs, "liftoff", "booster")
    assert wait_for(lambda: ov.director_state()["program"] == "boo_cam")
    assert ov.director_state()["pip"] == "sus_cam"
