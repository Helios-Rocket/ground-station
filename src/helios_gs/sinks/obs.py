"""OBS Studio control over obs-websocket v5 (built into OBS >= 28).

Enable it in OBS: *Tools -> WebSocket Server Settings -> Enable*, note the
port/password and put them in the config.

The plugin reconnects automatically, publishes ``stream.<name>`` status once
a second (``connected``, ``streaming``, ``recording``, timecodes, bytes), and
accepts commands:

* ``start_stream`` / ``stop_stream`` / ``start_record`` / ``stop_record``
* ``set_scene`` (scene)
* ``setup_scene``: create a scene (default "Helios") with one full-canvas
  Browser Source showing the broadcast page (cameras + overlays). Idempotent.
* ``set_stream_key`` (key[, server]): configure a custom RTMP target, e.g.
  YouTube ``rtmp://a.rtmp.youtube.com/live2``.
* ``refresh_overlay``: reload the Browser Source (like its *Refresh cache of
  current page* button).

After ``setup_scene`` (and on connect, if the scene exists) the plugin checks
that OBS actually draws the page: it grabs a small screenshot of the Browser
Source. A completely transparent one means OBS's built-in browser is not
loading pages (seen on macOS: its renderer helper never starts). It then
refreshes the source once and, if it is still empty, turns WAITING with
"restart OBS" and says so in the Stream panel (``overlay_ok`` in the status).
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from typing import Any

import cv2
import numpy as np
from pydantic import BaseModel

from ..core.plugin import Plugin, State, register_plugin

try:  # Imported lazily-safe so tests can monkeypatch ReqClient.
    from obsws_python import ReqClient
except Exception:  # pragma: no cover
    ReqClient = None  # type: ignore[assignment,misc]

YOUTUBE_RTMP = "rtmp://a.rtmp.youtube.com/live2"


class ObsOptions(BaseModel):
    host: str = "localhost"
    port: int = 4455
    password: str = ""
    reconnect_s: float = 3.0
    poll_s: float = 1.0
    scene: str = "Helios"
    #: Overlay URL for setup_scene; default derived from an ``overlay`` plugin.
    overlay_url: str | None = None
    #: Deprecated (ignored): the broadcast page shows the cameras the overlay's
    #: director picks; choose them in the Stream panel.
    videos: list[str] = []
    canvas: tuple[int, int] = (1920, 1080)
    #: Optionally set the stream key on connect (else use what OBS has).
    stream_key: str | None = None
    stream_server: str = YOUTUBE_RTMP
    #: Seconds after setup/refresh before checking that OBS draws the page
    #: (0 = never check).
    render_check_s: float = 8.0


@register_plugin("obs")
class ObsControl(Plugin):
    """Controls OBS Studio (stream/record/scene) over obs-websocket v5."""

    Options = ObsOptions
    stop_order = 60

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.client: Any = None
        self._clock = threading.Lock()
        self.status_data: dict[str, Any] = {"connected": False}
        #: None = unknown/not checked, True = OBS draws the page, False = blank.
        self.overlay_ok: bool | None = None
        self._check_at: float | None = None
        self._refreshed = False

    def on_start(self) -> None:
        # obsws_python logs a full traceback on every failed connect; we report
        # connection state ourselves, so keep its logger quiet.
        logging.getLogger("obsws_python").setLevel(logging.CRITICAL)
        self.accept_commands()

    def _connect(self) -> bool:
        o = self.opts
        try:
            self.client = ReqClient(host=o.host, port=o.port, password=o.password, timeout=3)
            ver = self.client.get_version()
            self.log.info("connected to OBS %s (websocket %s)", ver.obs_version,
                          ver.obs_web_socket_version)
            self.count("connects")
            if o.stream_key:
                self._set_stream_key(o.stream_key, o.stream_server)
            self._schedule_check(refreshed=False)
            return True
        except Exception as e:  # noqa: BLE001 - OBS not running is normal
            self.client = None
            self.set_state(State.WAITING, f"OBS not reachable at {o.host}:{o.port} ({e})")
            return False

    def run(self) -> None:
        while not self.stopping:
            if self.client is None and not self._connect():
                if self.sleep(self.opts.reconnect_s):
                    return
                continue
            try:
                with self._clock:
                    s = self.client.get_stream_status()
                    r = self.client.get_record_status()
                    if self._check_at is not None and time.monotonic() >= self._check_at:
                        self._check_render()
                self.status_data = {
                    "connected": True,
                    "streaming": s.output_active,
                    "stream_timecode": s.output_timecode,
                    "stream_bytes": s.output_bytes,
                    "stream_skipped_frames": getattr(s, "output_skipped_frames", None),
                    "recording": r.output_active,
                    "record_timecode": r.output_timecode,
                    "overlay_ok": self.overlay_ok,
                }
                self.mark_data()
                if self.overlay_ok is False:
                    self.set_state(State.WAITING, "OBS shows a blank overlay: its browser is not "
                                   "loading pages. Restart OBS, then Setup scene.")
                else:
                    self.set_state(State.OK, ("LIVE " if s.output_active else "") +
                                   ("REC" if r.output_active else "") or "connected, idle")
            except Exception as e:  # noqa: BLE001
                self.log.warning("lost OBS connection: %s", e)
                self.client = None
                self.status_data = {"connected": False}
            self.publish("stream", dict(self.status_data))
            if self.sleep(self.opts.poll_s):
                return

    def on_stop(self) -> None:
        c, self.client = self.client, None
        if c is not None:
            try:
                c.disconnect()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ commands
    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if self.client is None:
            raise ConnectionError("OBS is not connected")
        with self._clock:
            if c in ("start_stream", "stop_stream", "start_record", "stop_record"):
                getattr(self.client, c)()
            elif c == "set_scene":
                self.client.set_current_program_scene(cmd["scene"])
            elif c == "setup_scene":
                self._setup_scene()
                self._schedule_check(refreshed=False)
            elif c == "refresh_overlay":
                self._refresh_overlay()
                self._schedule_check(refreshed=True)
            elif c == "set_stream_key":
                self._set_stream_key(cmd["key"], cmd.get("server", YOUTUBE_RTMP))
            else:
                raise ValueError(f"unknown OBS command {c!r}")
        self.log.info("OBS: %s", c)

    def _overlay_url(self) -> str:
        if self.opts.overlay_url:
            base = self.opts.overlay_url
        else:
            base = "http://127.0.0.1:8765/"
            app = self.ctx.app
            for p in (app.plugins.values() if app else []):
                if p.type_name == "overlay":
                    base = p.url + "/"
                    break
        return base

    def _setup_scene(self) -> None:
        o = self.opts
        scenes = [s["sceneName"] for s in self.client.get_scene_list().scenes]
        if o.scene not in scenes:
            self.client.create_scene(o.scene)
        items = [i["sourceName"] for i in self.client.get_scene_item_list(o.scene).scene_items]
        name = f"{o.scene} Overlay"
        # reroute_audio = "Control audio via OBS": the announcer voice the page plays
        # goes into the stream mix (and OBS's meters), not the laptop speakers.
        settings = {"url": self._overlay_url(), "width": o.canvas[0], "height": o.canvas[1],
                    "reroute_audio": True}
        if name in items:
            self.client.set_input_settings(name, settings, True)
        else:
            self.client.create_input(o.scene, name, "browser_source", settings, True)
        self.client.set_current_program_scene(o.scene)

    # ------------------------------------------------------- render check
    @property
    def source_name(self) -> str:
        return f"{self.opts.scene} Overlay"

    def _schedule_check(self, refreshed: bool) -> None:
        if self.opts.render_check_s > 0:
            self._check_at = time.monotonic() + self.opts.render_check_s
            self._refreshed = refreshed
            if not refreshed:
                self.overlay_ok = None

    def _refresh_overlay(self) -> None:
        self.client.press_input_properties_button(self.source_name, "refreshnocache")

    def _check_render(self) -> None:
        """Is OBS drawing anything for the Browser Source? (called with the lock held)"""
        self._check_at = None
        try:
            shot = self.client.get_source_screenshot(self.source_name, "png", 64, 36, -1)
        except Exception as e:  # noqa: BLE001 - no such source yet: nothing to check
            self.log.debug("overlay render check skipped: %s", e)
            return
        ok = screenshot_has_content(shot.image_data)
        if ok:
            if self.overlay_ok is False:
                self.log.info("OBS now draws the overlay")
            self.overlay_ok = True
        elif not self._refreshed:
            self.log.warning("OBS shows nothing for the overlay; refreshing the Browser Source")
            self._refresh_overlay()
            self._schedule_check(refreshed=True)
        else:
            if self.overlay_ok is not False:
                self.log.warning("OBS still shows a blank overlay at %s: OBS's built-in browser is "
                                 "not loading pages. Restart OBS, then press Setup scene.",
                                 self._overlay_url())
            self.overlay_ok = False

    def _set_stream_key(self, key: str, server: str) -> None:
        self.client.set_stream_service_settings("rtmp_custom", {"server": server, "key": key})


def screenshot_has_content(data_url: str) -> bool:
    """True unless an OBS source screenshot (``data:image/png;base64,...``) is fully transparent
    (or undecodable)."""
    try:
        raw = base64.b64decode(data_url.split(",", 1)[-1])
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    except Exception:  # noqa: BLE001
        return False
    if img is None:
        return False
    if img.ndim == 3 and img.shape[2] == 4:
        return bool(img[:, :, 3].max() > 0)
    return True
