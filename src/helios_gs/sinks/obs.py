"""OBS Studio control over obs-websocket v5 (built into OBS >= 28).

Enable it in OBS: *Tools -> WebSocket Server Settings -> Enable*, note the
port/password and put them in the config.

The plugin reconnects automatically, publishes ``stream.<name>`` status once
a second (``connected``, ``streaming``, ``recording``, timecodes, bytes), and
accepts commands:

* ``start_stream`` / ``stop_stream`` / ``start_record`` / ``stop_record``
* ``set_scene`` (scene)
* ``setup_scene``: create a scene (default "Helios") with a Browser Source
  pointing at the overlay server, including video tiles. Idempotent.
* ``set_stream_key`` (key[, server]): configure a custom RTMP target, e.g.
  YouTube ``rtmp://a.rtmp.youtube.com/live2``.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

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
    #: Video plugin names to show as tiles in the overlay browser source.
    videos: list[str] = []
    canvas: tuple[int, int] = (1920, 1080)
    #: Optionally set the stream key on connect (else use what OBS has).
    stream_key: str | None = None
    stream_server: str = YOUTUBE_RTMP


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
                self.status_data = {
                    "connected": True,
                    "streaming": s.output_active,
                    "stream_timecode": s.output_timecode,
                    "stream_bytes": s.output_bytes,
                    "stream_skipped_frames": getattr(s, "output_skipped_frames", None),
                    "recording": r.output_active,
                    "record_timecode": r.output_timecode,
                }
                self.mark_data()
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
        if self.opts.videos:
            base += "?video=" + ",".join(self.opts.videos)
        return base

    def _setup_scene(self) -> None:
        o = self.opts
        scenes = [s["sceneName"] for s in self.client.get_scene_list().scenes]
        if o.scene not in scenes:
            self.client.create_scene(o.scene)
        items = [i["sourceName"] for i in self.client.get_scene_item_list(o.scene).scene_items]
        name = f"{o.scene} Overlay"
        settings = {"url": self._overlay_url(), "width": o.canvas[0], "height": o.canvas[1],
                    "reroute_audio": False}
        if name in items:
            self.client.set_input_settings(name, settings, True)
        else:
            self.client.create_input(o.scene, name, "browser_source", settings, True)
        self.client.set_current_program_scene(o.scene)

    def _set_stream_key(self, key: str, server: str) -> None:
        self.client.set_stream_service_settings("rtmp_custom", {"server": server, "key": key})
