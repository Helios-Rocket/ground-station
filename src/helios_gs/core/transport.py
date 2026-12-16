"""Byte-stream transports addressed by a URL-ish ``port`` string.

Every serial-style plugin opens its device via :func:`open_transport`, so the
same plugin works against real hardware, a simulator, or a replay:

=============================  ==================================================
``/dev/ttyUSB0``, ``COM5``     Real serial port (pyserial).
``socket://host:port``         Raw TCP (pyserial URL handler), e.g. ser2net.
``loop://``                    pyserial loopback (tests).
``sim://<device>?k=v&...``     In-process simulator (see :mod:`helios_gs.sim`).
``replay://<path>?speed=1``    Re-feed a recorded ``.hgsraw`` file.
=============================  ==================================================

All returned objects support the subset of the pyserial API we use:
``read(n)``, ``write(b)``, ``in_waiting``, ``close()``, ``is_open``.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

import serial


class Transport(Protocol):
    is_open: bool

    @property
    def in_waiting(self) -> int: ...
    def read(self, size: int = 1) -> bytes: ...
    def write(self, data: bytes) -> int | None: ...
    def close(self) -> None: ...


def parse_params(query: str) -> dict[str, str]:
    return dict(parse_qsl(query, keep_blank_values=True))


def open_transport(port: str, baudrate: int = 115200, timeout: float = 0.1) -> Transport:
    """Open ``port`` and return a pyserial-compatible object."""
    if port.startswith("sim://"):
        from ..sim.devices import create_sim_device

        u = urlsplit(port)
        return create_sim_device(u.netloc, parse_params(u.query), timeout=timeout)
    if port.startswith("replay://"):
        rest = port[len("replay://") :]
        path, _, query = rest.partition("?")
        params = parse_params(query)
        return ReplayTransport(
            path, speed=float(params.get("speed", 1.0)), loop=params.get("loop") == "1",
            timeout=timeout,
        )
    return serial.serial_for_url(port, baudrate=baudrate, timeout=timeout, write_timeout=1.0)


class FakeSerial:
    """Thread-safe in-memory serial port base class for simulators and replay.

    Producer threads call :meth:`feed`; the consumer uses ``read``. Writes are
    passed to :meth:`on_write`, which simulators override to react to commands.
    """

    def __init__(self, timeout: float = 0.1, max_buffer: int = 16 << 20):
        self.timeout = timeout
        self.max_buffer = max_buffer
        self._buf = bytearray()
        self._cv = threading.Condition()
        self.is_open = True
        self.written = bytearray()  # everything the GS sent, handy in tests
        self.overflowed = 0

    def feed(self, data: bytes) -> None:
        with self._cv:
            if len(self._buf) + len(data) > self.max_buffer:
                # Mimic a UART FIFO overrun: drop the new bytes.
                self.overflowed += len(data)
                return
            self._buf += data
            self._cv.notify()

    @property
    def in_waiting(self) -> int:
        return len(self._buf)

    def read(self, size: int = 1) -> bytes:
        if not self.is_open:
            raise serial.SerialException("port closed")
        with self._cv:
            if not self._buf:
                self._cv.wait(self.timeout)
            if not self.is_open:
                raise serial.SerialException("port closed")
            out = bytes(self._buf[:size])
            del self._buf[:size]
            return out

    def write(self, data: bytes) -> int:
        if not self.is_open:
            raise serial.SerialException("port closed")
        self.written += data
        self.on_write(bytes(data))
        return len(data)

    def on_write(self, data: bytes) -> None:
        """Override to react to bytes written by the ground station."""

    def flush(self) -> None:
        pass

    def close(self) -> None:
        with self._cv:
            self.is_open = False
            self._cv.notify_all()


class ReplayTransport(FakeSerial):
    """Plays back a raw log with original timing scaled by ``speed`` (0 = max speed)."""

    def __init__(self, path: str, speed: float = 1.0, loop: bool = False, timeout: float = 0.1):
        super().__init__(timeout=timeout, max_buffer=1 << 30)
        self.path = path
        self.speed = speed
        self.loop = loop
        self.finished = threading.Event()
        self._t = threading.Thread(target=self._play, name=f"replay:{path}", daemon=True)
        self._t.start()

    def _play(self) -> None:
        from .rawlog import read_raw_log

        while self.is_open:
            t0_rec = None
            t0 = time.monotonic()
            for rec in read_raw_log(self.path):
                if not self.is_open:
                    return
                if t0_rec is None:
                    t0_rec = rec.t_mono_ns
                if self.speed > 0:
                    due = t0 + (rec.t_mono_ns - t0_rec) / 1e9 / self.speed
                    delay = due - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                else:
                    # Max speed, but don't balloon memory: wait for the reader.
                    while self.is_open and len(self._buf) > (4 << 20):
                        time.sleep(0.001)
                self.feed(rec.data)
            if not self.loop:
                self.finished.set()
                return


def describe_ports() -> list[dict[str, Any]]:
    """List serial ports on this machine (for the UI's port picker)."""
    from serial.tools import list_ports

    return [
        {"device": p.device, "description": p.description, "hwid": p.hwid}
        for p in sorted(list_ports.comports(), key=lambda p: p.device)
    ]
