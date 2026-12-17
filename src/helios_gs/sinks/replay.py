"""Instant replay: a rolling buffer of recent camera frames for the broadcast.

The overlay keeps the last ``seconds`` of every camera as small JPEGs (a few
MB per camera). A *clip* is a frozen copy of part of that buffer, so it can be
played back (in slow motion) while the buffer moves on. The page plays clips
from ``/replay/<id>.mjpg``; the server paces the frames by their original
timestamps divided by the replay speed.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np


@dataclass
class Clip:
    id: int
    camera: str
    frames: list[tuple[float, bytes]]  # (wall time, jpeg)
    speed: float = 0.5
    label: str = ""
    created: float = field(default_factory=time.time)

    @property
    def duration_s(self) -> float:
        """Playback duration at ``speed``."""
        if len(self.frames) < 2:
            return 0.0
        return (self.frames[-1][0] - self.frames[0][0]) / max(self.speed, 0.05)


class ReplayBuffer:
    """Per-camera ring buffers of (wall time, JPEG), filled by :meth:`capture`."""

    def __init__(self, seconds: float = 30.0, fps: float = 12.0, width: int = 960, quality: int = 75):
        self.seconds, self.fps, self.width, self.quality = seconds, fps, width, quality
        self.frames: dict[str, deque[tuple[float, bytes]]] = {}
        self._last_t: dict[str, float] = {}
        self._lock = threading.Lock()
        self.clips: dict[int, Clip] = {}
        self._next_id = 1
        self.encode_ms = 0.0

    def encode(self, frame: np.ndarray) -> bytes:
        h, w = frame.shape[:2]
        if w > self.width:
            frame = cv2.resize(frame, (self.width, int(h * self.width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        return buf.tobytes() if ok else b""

    def capture(self, cameras: dict[str, Any], now: float | None = None) -> int:
        """Add any new frame of each camera (``{name: plugin with latest/latest_t}``)."""
        now = time.time() if now is None else now
        n = 0
        for name, p in cameras.items():
            frame, t = getattr(p, "latest", None), getattr(p, "latest_t", 0.0)
            if frame is None or not t or t == self._last_t.get(name):
                continue
            if t - self._last_t.get(name, 0.0) < 0.9 / self.fps:
                continue  # keep the buffer at ~fps whatever the camera rate
            self._last_t[name] = t
            t0 = time.perf_counter()
            jpg = self.encode(frame)
            self.encode_ms = (time.perf_counter() - t0) * 1000
            with self._lock:
                q = self.frames.setdefault(name, deque())
                q.append((t, jpg))
                while q and q[0][0] < now - self.seconds:
                    q.popleft()
            n += 1
        return n

    def clip(self, camera: str, start: float, end: float, speed: float = 0.5, label: str = "") -> Clip | None:
        """Freeze ``camera``'s frames between wall times ``start`` and ``end`` into a clip."""
        with self._lock:
            frames = [f for f in self.frames.get(camera, ()) if start <= f[0] <= end]
        if len(frames) < 2:
            return None
        c = Clip(self._next_id, camera, frames, max(0.05, min(4.0, speed)), label)
        self._next_id += 1
        self.clips[c.id] = c
        for old in sorted(self.clips)[:-4]:  # keep the last few clips only
            del self.clips[old]
        return c

    def span(self, camera: str) -> tuple[float, float] | None:
        with self._lock:
            q = self.frames.get(camera)
            return (q[0][0], q[-1][0]) if q else None

    def bytes_used(self) -> int:
        with self._lock:
            return sum(len(j) for q in self.frames.values() for _, j in q)
