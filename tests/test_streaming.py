"""Overlay HTTP/WS/MJPEG server and OBS control (with a fake obs-websocket client)."""

import asyncio
import json
import socket
import urllib.request
from types import SimpleNamespace

import aiohttp
import pytest

from helios_gs.core.plugin import State
from helios_gs.sinks import obs as obs_mod
from tests.conftest import wait_for


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_overlay_endpoints(make_station):
    port = free_port()
    gs = make_station([
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"},
        {"name": "cam", "type": "video", "device": "sim", "width": 160, "height": 120,
         "record": False},
        {"name": "overlay", "type": "overlay", "port": port, "push_hz": 20},
    ])
    gs.start()
    ov = gs.plugin("overlay")
    assert ov.wait_ready() and ov.status.state is State.OK
    base = f"http://127.0.0.1:{port}"
    page = urllib.request.urlopen(base + "/").read()
    assert b"/static/overlay.js" in page and b'id="stage"' in page
    assert b"connect()" in urllib.request.urlopen(base + "/static/overlay.js").read()
    assert urllib.request.urlopen(base + "/static/overlay.css").headers["Content-Type"].startswith("text/css")
    assert wait_for(lambda: "fw" in json.loads(
        urllib.request.urlopen(base + "/api/state").read()).get("position", {}))
    assert wait_for(lambda: gs.plugin("cam").latest is not None)
    jpg = urllib.request.urlopen(base + "/video/cam.jpg").read()
    assert jpg[:2] == b"\xff\xd8"  # JPEG SOI

    async def client():
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(base + "/ws") as ws:
                msgs = [json.loads((await ws.receive()).data) for _ in range(3)]
            async with s.get(base + "/video/cam.mjpg") as r:
                assert r.headers["Content-Type"].startswith("multipart/x-mixed-replace")
                buf = b""
                while buf.count(b"--frame") < 3:
                    buf += await r.content.read(4096)
            async with s.get(base + "/video/nope.mjpg") as r:
                assert r.status == 404
        return msgs

    msgs = asyncio.run(client())
    assert all("t" in m for m in msgs) and "fw" in msgs[-1]["telemetry"]


def test_overlay_port_in_use_reports_error(make_station):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        gs = make_station([{"name": "overlay", "type": "overlay", "port": port}])
        gs.start()
        assert wait_for(lambda: gs.plugin("overlay").status.state is State.ERROR)
    finally:
        s.close()


class FakeOBS:
    """Minimal stand-in for obsws_python.ReqClient."""

    instances = []
    fail_connect = False

    def __init__(self, **kw):
        if FakeOBS.fail_connect:
            raise ConnectionRefusedError("no OBS")
        self.kw = kw
        self.calls = []
        self.streaming = False
        self.scenes = ["Scene"]
        self.items = {}
        FakeOBS.instances.append(self)

    def get_version(self):
        return SimpleNamespace(obs_version="31.0", obs_web_socket_version="5.5")

    def get_stream_status(self):
        return SimpleNamespace(output_active=self.streaming, output_timecode="00:00:01",
                               output_bytes=10)

    def get_record_status(self):
        return SimpleNamespace(output_active=False, output_timecode="00:00:00")

    def start_stream(self):
        self.calls.append("start_stream")
        self.streaming = True

    def stop_stream(self):
        self.calls.append("stop_stream")
        self.streaming = False

    def get_scene_list(self):
        return SimpleNamespace(scenes=[{"sceneName": s} for s in self.scenes])

    def create_scene(self, name):
        self.scenes.append(name)

    def get_scene_item_list(self, name):
        return SimpleNamespace(scene_items=[{"sourceName": n} for n in self.items.get(name, [])])

    def create_input(self, scene, name, kind, settings, enabled):
        self.items.setdefault(scene, []).append(name)
        self.calls.append(("create_input", kind, settings["url"]))

    def set_input_settings(self, name, settings, overlay):
        self.calls.append(("set_input_settings", settings["url"]))

    def set_current_program_scene(self, name):
        self.calls.append(("scene", name))

    def set_stream_service_settings(self, t, s):
        self.calls.append(("service", t, s["key"]))

    def disconnect(self):
        pass

    #: What the Browser Source draws: "blank" (transparent), "page", or "after_refresh".
    render = "page"

    def get_source_screenshot(self, name, fmt, w, h, q):
        import base64

        import cv2
        import numpy as np

        if name not in sum(self.items.values(), []):
            raise RuntimeError("no such source")
        img = np.zeros((h, w, 4), np.uint8)
        refreshed = ("refresh", name) in self.calls
        if FakeOBS.render == "page" or (FakeOBS.render == "after_refresh" and refreshed):
            img[:, :] = (20, 10, 5, 255)
        ok, png = cv2.imencode(".png", img)
        return SimpleNamespace(image_data="data:image/png;base64," + base64.b64encode(png).decode())

    def press_input_properties_button(self, name, prop):
        assert prop == "refreshnocache"
        self.calls.append(("refresh", name))


@pytest.fixture
def fake_obs(monkeypatch):
    FakeOBS.instances = []
    FakeOBS.fail_connect = False
    FakeOBS.render = "page"
    monkeypatch.setattr(obs_mod, "ReqClient", FakeOBS)
    return FakeOBS


def test_obs_commands_and_status(make_station, fake_obs):
    gs = make_station([
        {"name": "overlay", "type": "overlay", "port": free_port()},
        {"name": "obs", "type": "obs", "poll_s": 0.05, "videos": ["cam"], "stream_key": "abcd"},
    ])
    st = gs.bus.subscribe("stream.obs")
    gs.start()
    assert wait_for(lambda: gs.plugin("obs").status.state is State.OK)
    client = fake_obs.instances[0]
    assert ("service", "rtmp_custom", "abcd") in client.calls
    gs.send_command("obs", "setup_scene")
    gs.send_command("obs", "setup_scene")  # idempotent: second time updates settings
    gs.send_command("obs", "start_stream")
    assert wait_for(lambda: any(m.data.get("streaming") for m in st.drain()))
    kinds = [c for c in client.calls if isinstance(c, tuple)]
    creates = [c for c in kinds if c[0] == "create_input"]
    assert len(creates) == 1 and creates[0][2].endswith("/")
    assert any(c[0] == "set_input_settings" for c in kinds)
    assert ("scene", "Helios") in kinds


def test_obs_unreachable_then_appears(make_station, fake_obs):
    fake_obs.fail_connect = True
    gs = make_station([{"name": "obs", "type": "obs", "reconnect_s": 0.05, "poll_s": 0.05}])
    gs.start()
    assert wait_for(lambda: "not reachable" in gs.plugin("obs").status.detail)
    gs.send_command("obs", "start_stream")  # must not crash while disconnected
    fake_obs.fail_connect = False
    assert wait_for(lambda: gs.plugin("obs").status.state is State.OK)


@pytest.mark.parametrize("render, refreshes, ok", [("page", 0, True), ("after_refresh", 1, True),
                                                   ("blank", 1, False)])
def test_obs_checks_that_the_overlay_is_drawn(make_station, fake_obs, render, refreshes, ok):
    fake_obs.render = render
    gs = make_station([{"name": "obs", "type": "obs", "poll_s": 0.02, "render_check_s": 0.05}])
    st = gs.bus.subscribe("stream.obs")
    gs.start()
    obs = gs.plugin("obs")
    assert wait_for(lambda: obs.status.state is State.OK)
    gs.send_command("obs", "setup_scene")
    assert wait_for(lambda: obs.overlay_ok is ok, timeout=3)
    client = fake_obs.instances[0]
    assert sum(1 for c in client.calls if c[0] == "refresh") == refreshes
    if ok:
        assert wait_for(lambda: obs.status.state is State.OK)
    else:
        assert wait_for(lambda: obs.status.state is State.WAITING and "Restart OBS" in obs.status.detail)
        assert wait_for(lambda: any(m.data.get("overlay_ok") is False for m in st.drain()))
        # Fixed (e.g. OBS restarted): a manual refresh re-checks and clears the warning.
        fake_obs.render = "page"
        gs.send_command("obs", "refresh_overlay")
        assert wait_for(lambda: obs.overlay_ok is True and obs.status.state is State.OK, timeout=3)


def test_screenshot_has_content():
    from helios_gs.sinks.obs import screenshot_has_content

    assert not screenshot_has_content("data:image/png;base64,bm90IGEgcG5n")
