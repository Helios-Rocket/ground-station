"""Instant replay: rolling camera buffer, clips, director commands, auto replays, the page."""

import time
import urllib.request

import numpy as np
import pytest

from helios_gs.sinks.replay import ReplayBuffer
from tests.conftest import wait_for
from tests.test_overlay_director import CAMS
from tests.test_streaming import free_port


class Cam:
    def __init__(self):
        self.latest, self.latest_t = None, 0.0

    def frame(self, t, v=0):
        self.latest = np.full((90, 160, 3), v, np.uint8)
        self.latest_t = t


def test_buffer_rate_window_and_clip():
    buf = ReplayBuffer(seconds=5, fps=10, width=80)
    cam = Cam()
    for i in range(2000):  # 20 s at 100 Hz, buffer keeps ~5 s at ~10 fps
        cam.frame(1000 + i / 100, i % 255)
        buf.capture({"c": cam}, now=1000 + i / 100)
    lo, hi = buf.span("c")
    assert hi >= 1019.85 and hi - lo <= 5.0
    assert 40 <= len(buf.frames["c"]) <= 56
    clip = buf.clip("c", hi - 2, hi, speed=0.5, label="X")
    assert clip and clip.label == "X" and clip.duration_s == pytest.approx(
        (clip.frames[-1][0] - clip.frames[0][0]) / 0.5)
    assert buf.clip("c", 0, 1) is None and buf.clip("nope", lo, hi) is None
    assert buf.bytes_used() > 0
    for _ in range(6):
        buf.clip("c", lo, hi)
    assert len(buf.clips) == 4  # old clips are dropped
    cam.latest = None
    assert buf.capture({"c": cam}) == 0


def test_buffer_downscales():
    buf = ReplayBuffer(width=80)
    import cv2

    jpg = buf.encode(np.zeros((360, 640, 3), np.uint8))
    assert cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR).shape == (45, 80, 3)


@pytest.fixture
def station(make_station):
    def make(**opts):
        port = free_port()
        ov_cfg = {"name": "overlay", "type": "overlay", "port": port, "replay_fps": 10, **opts}
        gs = make_station(CAMS + [ov_cfg])
        gs.start()
        ov = gs.plugin("overlay")
        assert ov.wait_ready()
        return gs, ov, f"http://127.0.0.1:{port}"
    return make


def test_replay_command_and_stream(station):
    gs, ov, base = station()
    def buffered():
        lo, hi = ov.replay.span("sus_cam") or (0, 0)
        return hi - lo > 1.5

    assert wait_for(buffered, timeout=6)
    gs.send_command("overlay", "replay", camera="sus_cam", seconds=1.0, speed=2.0, label="Test")
    assert wait_for(lambda: ov.director_state().get("replay") is not None, timeout=3)
    rp = ov.director_state()["replay"]
    assert rp["camera"] == "sus_cam" and rp["label"] == "Test" and rp["speed"] == 2.0
    with urllib.request.urlopen(f"{base}/replay/{rp['id']}.mjpg", timeout=5) as r:
        body = r.read()  # the stream ends after the clip
    assert body.count(b"--frame") >= 3
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(f"{base}/replay/999.mjpg", timeout=5)
    assert wait_for(lambda: ov.director_state().get("replay") is None, timeout=5)  # ends by itself
    gs.send_command("overlay", "replay", seconds=1.0, speed=0.25)  # default: the program camera
    assert wait_for(lambda: ov.director_state().get("replay") is not None, timeout=3)
    gs.send_command("overlay", "stop_replay")
    assert wait_for(lambda: ov.director_state().get("replay") is None, timeout=3)


def test_auto_replay_after_event(station):
    gs, ov, _ = station(auto_replays=[{"event": "liftoff", "camera": "@booster", "before_s": 1.0,
                                       "after_s": 0.5, "delay_s": 0.8, "speed": 1.0}])
    time.sleep(1.6)
    gs.bus.publish("event.flight", {"event": "liftoff", "vehicle": "booster", "t_wall": time.time() - 0.5},
                   source="flight")
    assert wait_for(lambda: ov.director_state().get("replay") is not None, timeout=4)
    rp = ov.director_state()["replay"]
    assert rp["camera"] == "boo_cam" and rp["label"] == "LIFTOFF"


def test_replay_off(station):
    gs, ov, _ = station(replay_s=0)
    assert ov.replay is None
    gs.send_command("overlay", "replay", seconds=2)
    time.sleep(0.3)
    assert ov.director_state().get("replay") is None
