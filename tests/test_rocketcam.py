"""Simulated onboard rocket camera: geometry, map ground texture, looks, speed, video plugin."""

import time

import numpy as np
import pytest

from helios_gs.core.attitude import from_tilt
from helios_gs.sim import flight as F
from helios_gs.sim.flight import FlightState
from helios_gs.sim.rocketcam import VIEWS, RocketCam, RocketCamCapture, camera_rays, procedural_ground


def state(alt=1000.0, tilt=0.0, heading=0.0, roll=0.0, phase="coast", accel=0.0, e=0.0, n=0.0):
    return FlightState(t=0, phase=phase, alt_agl=alt, vvel=0, accel=accel, lat=35.35, lon=-117.8,
                       alt_msl=alt + 620, hvel=0, q=from_tilt(tilt, heading, roll), east_m=e, north_m=n)


def bgr_mean(img, rows):
    return img[rows].reshape(-1, 3).mean(axis=0)


def is_sky(bgr):
    b, g, r = bgr
    return b > r + 15


def test_views_are_right_handed_orthonormal():
    for name, m in VIEWS.items():
        assert np.allclose(m @ m.T, np.eye(3), atol=1e-9), name
        assert np.allclose(np.cross(m[1], m[2]), m[0]), name


def test_camera_rays_unit_and_centered():
    r = camera_rays(64, 36, 90)
    assert r.shape == (36, 64, 3)
    assert np.allclose(np.linalg.norm(r, axis=-1), 1, atol=1e-5)
    # Centre ray points forward; corners within the field of view.
    assert r[18, 32, 2] > 0.99
    assert np.degrees(np.arccos(r[18, 0, 2])) == pytest.approx(45, abs=2)


def test_side_view_shows_sky_above_ground_below():
    cam = RocketCam("sustainer", 320, 180, view="side", maps_dir=None)
    img = cam.render(state(alt=500))
    assert img.shape == (180, 320, 3) and img.dtype == np.uint8
    assert is_sky(bgr_mean(img, slice(0, 40)))
    assert not is_sky(bgr_mean(img, slice(140, 180)))


def test_down_view_sees_ground_going_up_and_sky_when_inverted():
    cam = RocketCam("sustainer", 320, 180, view="down", maps_dir=None)
    up = cam.render(state(alt=3000, tilt=0))  # nose up: looking aft = down at the ground
    assert not is_sky(bgr_mean(up, slice(40, 120)))
    inv = cam.render(state(alt=3000, tilt=180))  # nose down: looking aft = up at the sky
    assert is_sky(bgr_mean(inv, slice(40, 120)))


def test_sky_darkens_with_altitude():
    cam = RocketCam("sustainer", 320, 180, view="up", maps_dir=None)
    low = cam.render(state(alt=100)).astype(float).mean()
    high = cam.render(state(alt=25_000)).astype(float).mean()
    assert high < low * 0.75


def test_plume_only_while_burning():
    cam = RocketCam("sustainer", 320, 180, view="down", maps_dir=None)
    off = cam.render(state(alt=300, phase="coast")).astype(float)
    on = cam.render(state(alt=300, phase="boost", accel=100)).astype(float)
    assert on[120:, 60:140].mean() > off[120:, 60:140].mean() + 10


def test_analog_look_is_noisy():
    st = state(alt=2000, tilt=30)
    dig = RocketCam("booster", 320, 180, view="side", look="digital", maps_dir=None).render(st)
    ana = RocketCam("booster", 320, 180, view="side", look="analog", maps_dir=None).render(st)
    assert dig.shape == ana.shape
    # Scanlines: alternate rows differ systematically.
    assert ana[0::2].astype(float).mean() < ana[1::2].astype(float).mean() - 5


def test_ground_uses_map_tiles(tmp_path, qapp):
    from tests.conftest import make_mbtiles

    maps = tmp_path / "maps"
    maps.mkdir()
    make_mbtiles(maps / "x-usgs_imagery.mbtiles", "#00c000", zooms=range(9, 16), radius=3,
                 center=(F.FAR_SITE[1], F.FAR_SITE[0]))
    cam = RocketCam("sustainer", 320, 180, view="down", maps_dir=maps)
    assert len(cam.mosaics) >= 2  # map levels + procedural fallback
    img = cam.render(state(alt=400, tilt=0))
    b, g, r = bgr_mean(img, slice(60, 120))
    assert g > r + 40 and g > b + 40  # green test tiles below the rocket


def test_black_nodata_tiles_fall_through(tmp_path, qapp):
    from tests.conftest import make_mbtiles

    maps = tmp_path / "maps"
    maps.mkdir()
    make_mbtiles(maps / "x-usgs_imagery.mbtiles", "#000000", zooms=range(9, 16), radius=3,
                 center=(F.FAR_SITE[1], F.FAR_SITE[0]))
    cam = RocketCam("sustainer", 320, 180, view="down", maps_dir=maps)
    img = cam.render(state(alt=400, tilt=0))
    assert bgr_mean(img, slice(60, 120)).mean() > 40  # procedural desert, not black


def test_procedural_ground_texture():
    m = procedural_ground(256)
    assert m.img.shape == (256, 256, 3) and m.img.std() > 3


def test_render_speed():
    cam = RocketCam("sustainer", 640, 360, view="down", maps_dir=None)
    cam.render(state())
    t0 = time.perf_counter()
    for i in range(20):
        cam.render(state(alt=1000 + i * 100, tilt=i, heading=i * 7, roll=i * 3, phase="boost", accel=50))
    ms = (time.perf_counter() - t0) / 20 * 1000
    assert ms < 30, f"{ms:.1f} ms per frame"


def test_capture_wrapper_parses_spec():
    cap = RocketCamCapture("sim:rocket?stage=booster&view=side&look=analog&fov=70&scale=0.25",
                           320, 180, 30, maps_dir=None)
    assert cap.stage == "booster" and cap.cam.view == "side" and cap.cam.look == "analog"
    assert cap.cam.iw == 80
    ok, frame = cap.read()
    assert ok and frame.shape == (180, 320, 3)
    import cv2

    assert cap.get(cv2.CAP_PROP_FRAME_WIDTH) == 320 and cap.isOpened()


def test_video_plugin_with_rocket_camera(make_station):
    from tests.conftest import wait_for

    gs = make_station([{"name": "cam", "type": "video", "device": "sim:rocket?stage=sustainer&scale=0.25",
                        "width": 160, "height": 90, "fps": 20, "record": False}])
    sub = gs.bus.subscribe("video.*")
    gs.start()
    assert wait_for(lambda: gs.plugins["cam"].latest is not None, timeout=5)
    assert gs.plugins["cam"].latest.shape == (90, 160, 3)
    assert wait_for(lambda: sub.drain(), timeout=5)
