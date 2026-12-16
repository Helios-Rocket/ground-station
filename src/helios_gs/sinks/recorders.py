"""Recording sinks.

* ``raw_recorder``: every ``raw.*`` byte chunk to ``<session>/raw/<source>.hgsraw``.
  Lossless; replay with ``port: replay://<file>``.
* ``jsonl_recorder``: parsed/derived messages to ``<session>/<file>.jsonl``, one
  JSON object per line: ``{"t": wall, "topic": ..., "src": ..., "data": {...}}``.

Both write on their own thread with large buffers and flush periodically, so
a burst of data costs memory briefly, never blocks a radio thread, and at most
``flush_s`` seconds of data are at risk on sudden power loss.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin
from ..core.rawlog import RawLogWriter


class RawRecorderOptions(BaseModel):
    patterns: list[str] = ["raw.*"]
    flush_s: float = 1.0
    #: fsync after flush (safer on power loss, slower). Off by default.
    fsync: bool = False


@register_plugin("raw_recorder")
class RawRecorder(Plugin):
    """Lossless recording of every raw byte chunk to <session>/raw/*.hgsraw."""

    Options = RawRecorderOptions
    stop_order = 100

    def on_start(self) -> None:
        self.dir = self.ctx.session_dir / "raw"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.writers: dict[str, RawLogWriter] = {}
        self.subscribe(*self.opts.patterns, handler=self._write, idle=self._flush,
                       idle_period=self.opts.flush_s, maxsize=1_000_000)
        self.set_state(State.OK, str(self.dir))

    def _write(self, msgs: list[Message]) -> None:
        for m in msgs:
            w = self.writers.get(m.topic)
            if w is None:
                fname = m.topic.split(".", 1)[-1].replace(".", "_") + ".hgsraw"
                w = self.writers[m.topic] = RawLogWriter(self.dir / fname)
            data = m.data if isinstance(m.data, bytes | bytearray) else str(m.data).encode()
            w.write(m.t_mono_ns, m.t_wall, bytes(data))
            self.count("bytes", len(data))
        self.mark_data()

    def _flush(self) -> None:
        for w in self.writers.values():
            w.flush()
            if self.opts.fsync:
                os.fsync(w._f.fileno())

    def on_stop(self) -> None:
        for w in self.writers.values():
            w.close()


class JsonlRecorderOptions(BaseModel):
    patterns: list[str] = ["telemetry.*", "position.*", "attitude.*", "tracker.*", "cmd.*",
                           "stream.*", "event.*", "mission.*"]
    filename: str = "telemetry.jsonl"
    flush_s: float = 1.0


def _json_default(o: Any) -> Any:
    if isinstance(o, bytes | bytearray):
        return o.hex()
    if isinstance(o, Path):
        return str(o)
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


@register_plugin("jsonl_recorder")
class JsonlRecorder(Plugin):
    """Parsed telemetry, positions, tracker state and commands to <session>/*.jsonl."""

    Options = JsonlRecorderOptions
    stop_order = 100

    def on_start(self) -> None:
        self.ctx.session_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.ctx.session_dir / self.opts.filename
        self._f = open(self.path, "a", encoding="utf-8", buffering=1 << 20)
        self.subscribe(*self.opts.patterns, handler=self._write, idle=self._flush,
                       idle_period=self.opts.flush_s, maxsize=1_000_000)
        self.set_state(State.OK, str(self.path))

    def _write(self, msgs: list[Message]) -> None:
        dumps = json.dumps
        lines = [
            dumps({"t": m.t_wall, "topic": m.topic, "src": m.source, "data": m.data},
                  default=_json_default, separators=(",", ":"))
            for m in msgs
            if not m.topic.startswith("video.")
        ]
        if lines:
            self._f.write("\n".join(lines) + "\n")
            self.count("records", len(lines))
            self.mark_data()

    def _flush(self) -> None:
        self._f.flush()

    def on_stop(self) -> None:
        self._f.close()


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Load a JSONL recording, skipping a possibly truncated final line."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out
