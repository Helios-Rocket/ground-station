"""Reusable base for any device that is a byte stream (USB serial, TCP, sim, replay).

:class:`SerialSource` handles the boring-but-critical parts once:

* opening the port and **reconnecting forever** when it is unplugged,
* reading in large chunks on a dedicated thread (pyserial releases the GIL
  while blocked, so many sources run in parallel),
* publishing every raw chunk (``raw.<name>``) for lossless recording,
* framing (lines by default) and publishing frames (``frame.<name>``),
* calling :meth:`SerialSource.parse_frame` and publishing results,
* thread-safe :meth:`SerialSource.write` for commands,
* health state: WAITING when the port is absent or data is stale.

A new line-based device usually only needs to override ``parse_frame``.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..core.plugin import Plugin, State, register_plugin
from ..core.transport import Transport, open_transport, release, reserve

#: The port setting of an input that should hold no device (Devices panel "(none)").
NO_PORT = "none"


def no_port(port: str | None) -> bool:
    return (port or "").strip().lower() in ("", NO_PORT)


class SerialOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Port path or URL (``/dev/ttyACM0``, ``COM4``, ``sim://...``, ``replay://...``).
    port: str
    baudrate: int = 115200
    #: Seconds between reconnect attempts.
    reconnect_s: float = 1.0
    #: Lines sent (with ``\n``) right after connecting.
    init_commands: list[str] = []
    #: Data older than this marks the source WAITING ("stale") in the UI.
    stale_after_s: float = 5.0
    #: Publish each frame on ``frame.<name>`` (debug console). Disable for huge rates.
    publish_frames: bool = True
    #: Line framing only: longest accepted line before it is force-split.
    max_line: int = 8192


class LineFramer:
    """Splits a byte stream into ``\\n``-terminated lines (``\\r`` stripped).

    Lines longer than ``max_line`` are emitted in pieces so a device spewing
    binary garbage without newlines cannot exhaust memory.
    """

    def __init__(self, max_line: int = 8192):
        self.max_line = max_line
        self._buf = bytearray()
        self.overlong = 0

    def feed(self, data: bytes) -> list[bytes]:
        self._buf += data
        if b"\n" not in data and len(self._buf) <= self.max_line:
            return []
        parts = self._buf.split(b"\n")
        rest = parts.pop()
        out = [p.rstrip(b"\r") for p in parts]
        while len(rest) > self.max_line:
            out.append(bytes(rest[: self.max_line]))
            rest = rest[self.max_line :]
            self.overlong += 1
        self._buf = bytearray(rest)
        return [o for o in out if o]


@register_plugin("serial_lines")
class SerialSource(Plugin):
    """Generic line-oriented serial source.

    Used directly (``type: serial_lines``) it records and shows raw lines from
    any device, which is handy for bring-up of new hardware. Subclasses add parsing.
    """

    Options = SerialOptions
    publishes = ("raw.<name>", "frame.<name>", "telemetry.<name>")

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self._ser: Transport | None = None
        self._wlock = threading.Lock()
        self.connected = threading.Event()
        self._reopen = threading.Event()  # set_port(): leave the current port, open the new one

    # ------------------------------------------------------------- overridables
    def make_framer(self) -> Any:
        return LineFramer(self.opts.max_line)

    def parse_frame(self, frame: bytes) -> None:
        """Parse one frame and publish results. Default: nothing (frames only)."""

    def frame_for_display(self, frame: bytes) -> str | bytes:
        return frame.decode("ascii", "replace")

    def on_connect(self) -> None:
        for cmd in self.opts.init_commands:
            self.write_line(cmd)

    # ------------------------------------------------------------------ writing
    def write(self, data: bytes) -> None:
        """Send bytes to the device. Raises ``ConnectionError`` if not connected."""
        ser = self._ser
        if ser is None:
            raise ConnectionError(f"{self.name}: not connected")
        with self._wlock:
            ser.write(data)
        self.count("tx_bytes", len(data))
        self.publish("frame", ">> " + data.decode("ascii", "replace").rstrip(), sub="tx")

    def write_line(self, text: str) -> None:
        self.write(text.encode("ascii") + b"\n")

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "raw":
            text = cmd["text"]
            self.write(text.encode() if isinstance(text, str) else text)
        elif cmd.get("cmd") == "set_port":
            self.set_port(str(cmd["port"]))
        else:
            super().handle_command(cmd)

    def set_port(self, port: str) -> None:
        """Switch to another port now (the Devices panel); the config file is not changed."""
        port = port.strip()
        if no_port(port):
            port = NO_PORT
        if not port or port == self.opts.port:
            return
        self.log.info("port changed: %s -> %s", self.opts.port, port)
        self.opts.port = port
        reserve(self.name, port)
        self._reopen.set()
        self.set_state(State.WAITING, "no port chosen" if no_port(port) else f"switching to {port}")

    # -------------------------------------------------------------- main loop
    def on_start(self) -> None:
        reserve(self.name, self.opts.port)
        self.accept_commands()

    def run(self) -> None:
        o = self.opts
        while not self.stopping:
            self._reopen.clear()
            if no_port(o.port):  # unassigned in the Devices panel: hold nothing until a port is chosen
                release(self.name)
                self.set_state(State.WAITING, "no port chosen")
                while not self._reopen.is_set():
                    if self.sleep(0.1):
                        return
                continue
            try:
                ser = open_transport(o.port, o.baudrate, timeout=0.1, owner=self.name,
                                     on_yield=self._reopen.set)
            except Exception as e:  # noqa: BLE001 - any open failure = retry later
                self.set_state(State.WAITING, f"cannot open {o.port}: {e}")
                if self._pause(o.reconnect_s):
                    break
                continue
            self._ser = ser
            self.connected.set()
            self.count("connects")
            dev = getattr(ser, "port", None) or o.port  # hwgrep://… -> the device it chose
            where = o.port if dev == o.port else f"{dev} ({o.port})"
            self.set_state(State.WAITING, f"connected to {where}, no data yet")
            self.log.info("connected to %s", where)
            try:
                self.on_connect()
                self._read_loop(ser)
            except Exception as e:  # noqa: BLE001
                if not self.stopping:
                    self.log.warning("connection lost on %s: %s", o.port, e)
                    self.set_state(State.ERROR, f"connection lost: {e}")
            finally:
                self.connected.clear()
                self._ser = None
                try:
                    ser.close()
                except Exception:  # noqa: BLE001
                    pass
                release(self.name)  # the device is free for another input
            if self._pause(o.reconnect_s):
                break

    def _pause(self, seconds: float) -> bool:
        """Wait before reconnecting; cut short by a port change. True = stop requested."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0 and not self._reopen.is_set():
            if self.sleep(min(0.1, left)):
                return True
        return self.stopping

    def _read_loop(self, ser: Transport) -> None:
        framer = self.make_framer()
        o = self.opts
        publish = self.bus.publish
        raw_topic, frame_topic = f"raw.{self.name}", f"frame.{self.name}"
        last_state_check = 0.0
        while not self.stopping and not self._reopen.is_set():
            waiting = ser.in_waiting
            data = ser.read(min(max(1, waiting), 1 << 16))
            if data:
                publish(raw_topic, data, self.name)
                self.count("rx_bytes", len(data))
                for frame in framer.feed(data):
                    self.count("frames")
                    if o.publish_frames:
                        publish(frame_topic, self.frame_for_display(frame), self.name)
                    try:
                        self.parse_frame(frame)
                    except Exception as e:  # noqa: BLE001 - bad data must never kill the reader
                        self.count("parse_errors")
                        self.log.debug("parse error: %s (%r)", e, frame[:80])
            now = time.monotonic()
            if now - last_state_check > 0.5:
                last_state_check = now
                self._update_health()

    def _update_health(self) -> None:
        age = self.status.data_age
        if age is None:
            return
        if age > self.opts.stale_after_s:
            self.set_state(State.WAITING, f"no data for {age:.0f}s")
        else:
            self.set_state(State.OK, f"{self.opts.port}")

    def emit(self, packet: dict[str, Any], position: dict[str, Any] | None = None,
             position_sub: str | None = None) -> None:
        """Publish a parsed packet (and optional normalised position), updating health."""
        self.publish("telemetry", packet)
        self.count("packets")
        if packet.get("crc_ok") is False:
            self.count("crc_errors")
        elif "parse_error" in packet:
            self.count("parse_errors")
        else:
            self.mark_data()  # only clean packets count towards "healthy"
        if position is not None:
            self.publish("position", position, sub=position_sub)
