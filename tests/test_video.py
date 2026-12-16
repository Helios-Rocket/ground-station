"""Video source with the synthetic camera: preview publication, recording, missing camera."""

import time

import cv2

from helios_gs.core.plugin import State
from tests.conftest import wait_for


def test_sim_camera_records_and_publishes(make_station):
    gs = make_station([{"name": "cam", "type": "video", "device": "sim", "width": 320,
                        "height": 240, "fps": 30, "preview_fps": 10}])
    vid = gs.bus.subscribe("video.cam")
    gs.start()
    time.sleep(1.5)
    p = gs.plugin("cam")
    assert p.status.state is State.OK
    assert p.latest is not None and p.latest.shape == (240, 320, 3)
    n_prev = len(vid.drain())
    assert 8 <= n_prev <= 20  # throttled to ~10 fps, not 30
    gs.stop()
    mp4 = gs.session_dir / "video" / "cam_001.mp4"
    csv = gs.session_dir / "video" / "cam_001.frames.csv"
    assert mp4.exists() and csv.exists()
    cap = cv2.VideoCapture(str(mp4))
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    rows = csv.read_text().strip().splitlines()[1:]
    assert frames >= 30 and len(rows) == frames == p.status.counters["recorded_frames"]


def test_missing_camera_waits(make_station):
    gs = make_station([{"name": "cam", "type": "video", "device": "/nonexistent/video99",
                        "reconnect_s": 0.1}])
    gs.start()
    assert wait_for(lambda: "not available" in gs.plugin("cam").status.detail, timeout=10)
    assert gs.plugin("cam").status.state is State.WAITING
