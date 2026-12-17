"""UVC webcam / capture-card video source (Eos digital video, booster analog capture).

Uses OpenCV ``VideoCapture`` which maps to AVFoundation (macOS), Media
Foundation / DirectShow (Windows) and V4L2 (Linux). Frames are:

* **recorded** to ``<session>/video/<name>_<segment>.mp4`` on a dedicated
  writer thread (a slow disk never stalls capture), with a sidecar
  ``.frames.csv`` of per-frame timestamps for syncing video with telemetry;
* **published** on ``video.<name>`` at a throttled ``preview_fps`` for the UI;
* kept as :attr:`VideoSource.latest` for the MJPEG endpoint OBS pulls from
  (a camera can generally be opened by only one application at a time, so the
  ground station owns the device and re-serves it).

``device: sim`` produces a synthetic test pattern so everything works without
a camera; ``device: "sim:rocket?stage=sustainer&view=down"`` renders a simulated
onboard camera from the simulated flight (see :mod:`helios_gs.sim.rocketcam`);
``device: "sim:tracking?stage=sustainer"`` a ground tracking camera following it
(see :mod:`helios_gs.sim.trackcam`).
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Literal

import cv2
import numpy as np
from pydantic import BaseModel

from ..core.plugin import Plugin, State, register_plugin

BACKENDS = {
    "any": cv2.CAP_ANY,
    "avfoundation": cv2.CAP_AVFOUNDATION,
    "dshow": cv2.CAP_DSHOW,
    "msmf": cv2.CAP_MSMF,
    "v4l2": cv2.CAP_V4L2,
    "ffmpeg": cv2.CAP_FFMPEG,
}


class VideoOptions(BaseModel):
    #: Camera index (0, 1, ...), a device path/URL, or ``"sim"``.
    device: int | str = 0
    backend: str = "any"
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    #: Request a camera pixel format, e.g. ``"MJPG"`` (needed for 1080p30 on most UVC cams).
    fourcc: str | None = None
    record: bool = True
    #: OpenCV fourcc for the recording container (mp4v works everywhere without extra codecs).
    record_codec: str = "mp4v"
    preview_fps: float = 15.0
    reconnect_s: float = 2.0
    #: Frames buffered for the writer before dropping (and counting) the oldest.
    write_queue: int = 120
    #: Where the camera is: ``onboard`` (on the vehicle) or ``ground`` (e.g. a
    #: tracking camera following the vehicle). The broadcast director uses it:
    #: ``@sustainer`` = that stage's onboard camera, ``@ground`` = a ground camera.
    mount: Literal["onboard", "ground"] = "onboard"


class _SimCamera:
    """Synthetic camera: moving gradient + timestamp, paced at ``fps``."""

    def __init__(self, width: int, height: int, fps: float):
        self.w, self.h, self.fps = width, height, fps
        self.n = 0
        self._next = time.monotonic()
        x = np.linspace(0, 255, width, dtype=np.float32)
        self._grad = np.tile(x, (height, 1))

    def isOpened(self) -> bool:  # noqa: N802 - mimic cv2 API
        return True

    def read(self) -> tuple[bool, np.ndarray]:
        self._next += 1.0 / self.fps
        delay = self._next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.n += 1
        shift = (self.n * 4) % 256
        g = ((self._grad + shift) % 256).astype(np.uint8)
        img = cv2.merge([g, np.full_like(g, 60), 255 - g])
        cv2.putText(img, f"SIM CAM  frame {self.n}  {time.strftime('%H:%M:%S')}", (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        return True, img

    def get(self, prop: int) -> float:
        return {cv2.CAP_PROP_FPS: self.fps, cv2.CAP_PROP_FRAME_WIDTH: self.w,
                cv2.CAP_PROP_FRAME_HEIGHT: self.h}.get(prop, 0.0)

    def set(self, prop: int, value: float) -> bool:
        return False

    def release(self) -> None:
        pass


@register_plugin("video")
class VideoSource(Plugin):
    """UVC webcam / capture card: records MP4, previews in UI, serves MJPEG to OBS."""

    Options = VideoOptions
    publishes = ("video.<name>",)

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.latest: np.ndarray | None = None
        self.latest_t = 0.0
        self.frame_event = threading.Condition()
        self._wq: queue.Queue[tuple[np.ndarray, int, float] | None] = queue.Queue(
            self.opts.write_queue)
        self._segment = 0

    def _open(self) -> Any:
        o = self.opts
        if o.device == "sim":
            return _SimCamera(o.width or 640, o.height or 360, o.fps or 30.0)
        if isinstance(o.device, str) and o.device.startswith("sim:rocket"):
            from ..sim.rocketcam import RocketCamCapture

            app = self.ctx.app
            maps = getattr(getattr(app, "config", None), "ui_settings", None)
            return RocketCamCapture(o.device, o.width or 640, o.height or 360, o.fps or 30.0,
                                    maps_dir=getattr(maps, "maps_dir", "maps"))
        if isinstance(o.device, str) and o.device.startswith("sim:tracking"):
            from ..sim.trackcam import TrackCamCapture

            app = self.ctx.app
            cfg = getattr(app, "config", None)
            loc = getattr(getattr(cfg, "station", None), "location", None)
            aim = None
            ref = o.device.partition("aim=tracker:")[2].split("&")[0]
            if ref and app is not None:
                def aim() -> tuple[float, float] | None:
                    st = getattr(app.plugins.get(ref), "state", None) or {}
                    return (st["az"], st["el"]) if st.get("az") is not None else None
            return TrackCamCapture(o.device, o.width or 640, o.height or 360, o.fps or 30.0,
                                   maps_dir=getattr(getattr(cfg, "ui_settings", None), "maps_dir", "maps"),
                                   station=(loc.lat, loc.lon) if loc else None, tracker_aim=aim)
        dev = int(o.device) if isinstance(o.device, str) and o.device.isdigit() else o.device
        cap = cv2.VideoCapture(dev, BACKENDS.get(o.backend, cv2.CAP_ANY))
        if not cap.isOpened():
            cap.release()
            return None
        if o.fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*o.fourcc))
        if o.width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, o.width)
        if o.height:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, o.height)
        if o.fps:
            cap.set(cv2.CAP_PROP_FPS, o.fps)
        return cap

    def run(self) -> None:
        o = self.opts
        while not self.stopping:
            cap = self._open()
            if cap is None:
                self.set_state(State.WAITING, f"camera {o.device!r} not available")
                if self.sleep(o.reconnect_s):
                    return
                continue
            fps = cap.get(cv2.CAP_PROP_FPS) or o.fps or 30.0
            self.status.counters["fps_nominal"] = fps
            self.count("connects")
            writer_thread = None
            if o.record:
                self._segment += 1
                writer_thread = threading.Thread(
                    target=self._writer, args=(self._segment, fps), daemon=True,
                    name=f"{self.name}-writer")
                writer_thread.start()
            try:
                self._capture_loop(cap)
            finally:
                cap.release()
                if writer_thread:
                    self._wq.put(None)  # end of segment
                    writer_thread.join(timeout=10)
            if not self.stopping:
                self.set_state(State.ERROR, "camera disconnected")
                self.sleep(o.reconnect_s)

    def _capture_loop(self, cap: Any) -> None:
        o = self.opts
        min_dt = 1.0 / o.preview_fps if o.preview_fps > 0 else float("inf")
        last_pub = 0.0
        fails = 0
        t_rate, n_rate = time.monotonic(), 0
        while not self.stopping:
            ok, frame = cap.read()
            if not ok or frame is None:
                fails += 1
                if fails > 30:  # ~1 s of failures: assume unplugged
                    return
                time.sleep(0.03)
                continue
            fails = 0
            mono, wall = time.monotonic_ns(), time.time()
            self.count("frames")
            n_rate += 1
            self.mark_data()
            with self.frame_event:
                self.latest, self.latest_t = frame, wall
                self.frame_event.notify_all()
            if o.record:
                try:
                    self._wq.put_nowait((frame, mono, wall))
                except queue.Full:
                    self.count("dropped_record_frames")
            now = time.monotonic()
            if now - last_pub >= min_dt:
                last_pub = now
                self.publish("video", frame)
            if now - t_rate >= 1.0:
                self.status.counters["fps"] = round(n_rate / (now - t_rate), 1)
                t_rate, n_rate = now, 0
                h, w = frame.shape[:2]
                self.set_state(State.OK, f"{w}x{h} @ {self.status.counters['fps']} fps")

    def _writer(self, segment: int, fps: float) -> None:
        out_dir = self.ctx.session_dir / "video"
        out_dir.mkdir(parents=True, exist_ok=True)
        base = out_dir / f"{self.name}_{segment:03d}"
        writer = None
        with open(base.with_suffix(".frames.csv"), "w", encoding="utf-8") as ts:
            ts.write("frame,t_mono_ns,t_wall\n")
            n = 0
            while True:
                item = self._wq.get()
                if item is None:
                    break
                frame, mono, wall = item
                if writer is None:
                    h, w = frame.shape[:2]
                    writer = cv2.VideoWriter(str(base.with_suffix(".mp4")),
                                             cv2.VideoWriter_fourcc(*self.opts.record_codec),
                                             fps, (w, h))
                    if not writer.isOpened():
                        self.log.error("cannot open video writer for %s", base)
                        self.set_state(State.ERROR, "video writer failed")
                        writer = None
                        continue
                writer.write(frame)
                ts.write(f"{n},{mono},{wall:.6f}\n")
                n += 1
                self.count("recorded_frames")
        if writer is not None:
            writer.release()

    def on_stop(self) -> None:
        with self.frame_event:
            self.frame_event.notify_all()
