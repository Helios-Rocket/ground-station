"""Byte-stream transports addressed by a URL-ish ``port`` string.

Every serial-style plugin opens its device via :func:`open_transport`, so the
same plugin works against real hardware, a simulator, or a replay:

=============================  ==================================================
``/dev/ttyUSB0``, ``COM5``     Real serial port (pyserial).
``socket://host:port``         Raw TCP (pyserial URL handler), e.g. ser2net.
``loop://``                    pyserial loopback (tests).
``sim://<device>?k=v&...``     In-process simulator (see :mod:`helios_gs.sim`).
``replay://<path>?speed=1``    Re-feed a recorded ``.hgsraw`` file.
``hwgrep://<regex>``           The first matching device no other input has
                               (``&n=N``: the N-th; ``&skip_busy`` accepted).
=============================  ==================================================

**One input per device.** Each opener names itself (``owner``); a device another
input already holds is refused ("in use by X"), so two readers never share a port
(both would lose data). Real ports are also opened exclusively (no other program,
e.g. a serial monitor, can open them meanwhile). :func:`release` frees the claim.

A device named outright by an input (:func:`reserve`) is that input's: ``hwgrep://``
passes over it even before it is opened, and an input that got it through a pattern
is asked to move (``on_yield``) when its owner wants it.

All returned objects support the subset of the pyserial API we use:
``read(n)``, ``write(b)``, ``in_waiting``, ``close()``, ``is_open``.
"""

from __future__ import annotations

import re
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


_claims: dict[str, str] = {}  # device (macOS tty/cu folded together) -> owner
_reserved: dict[str, str] = {}  # device named outright in an input's port -> that input
_loose: dict[str, Any] = {}  # owner holding a device found by hwgrep -> "move" callback
_claims_lock = threading.Lock()


def _key(device: str) -> str:
    return re.sub(r"^/dev/(tty|cu)\.", "/dev/", device)


def claimed_by(device: str) -> str | None:
    with _claims_lock:
        return _claims.get(_key(device))


def release(owner: str) -> None:
    """Free every device ``owner`` holds."""
    with _claims_lock:
        for k in [k for k, v in _claims.items() if v == owner]:
            del _claims[k]
        _loose.pop(owner, None)


def reserve(owner: str, port: str) -> None:
    """``owner``'s port setting: a device path there is kept for it (patterns pass it by)."""
    with _claims_lock:
        for k in [k for k, v in _reserved.items() if v == owner]:
            del _reserved[k]
        if port and "://" not in port:
            _reserved[_key(port)] = owner


def _hwgrep(spec: str, owner: str | None) -> str:
    """Resolve ``hwgrep://regex[&n=N][&skip_busy]`` to a device no other input holds."""
    from serial.tools import list_ports

    regex, *opts = spec.split("&")
    n = next((int(o[2:]) for o in opts if o.startswith("n=") and o[2:].isdigit()), 0)
    matches = sorted(p.device for p in list_ports.grep(regex))
    with _claims_lock:
        mine = (None, owner)
        free = [d for d in matches if _claims.get(_key(d)) in mine and _reserved.get(_key(d)) in mine]
        taken = {d: _claims.get(_key(d)) or _reserved[_key(d)] for d in matches if d not in free}
    if n < len(free):
        return free[n]
    why = f"; in use: {', '.join(f'{d} by {o}' for d, o in taken.items())}" if taken else ""
    raise serial.SerialException(f"no free device matches {regex!r}{why}")


def open_transport(port: str, baudrate: int = 115200, timeout: float = 0.1,
                   owner: str | None = None, on_yield: Any = None) -> Transport:
    """Open ``port`` and return a pyserial-compatible object.

    ``owner`` (the plugin's name) claims the device: no other owner can open it until
    :func:`release`. Without an owner nothing is claimed or checked.
    """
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
    loose = port.startswith("hwgrep://")
    if loose:
        port = _hwgrep(port[len("hwgrep://"):], owner)
    if "://" in port:  # socket://, loop://, rfc2217://: not a device to claim
        return serial.serial_for_url(port, baudrate=baudrate, timeout=timeout, write_timeout=1.0)
    with _claims_lock:
        holder = _claims.get(_key(port))
        move = _loose.get(holder) if holder and not loose else None
        if not (owner and holder not in (None, owner)):
            if owner:
                _claims[_key(port)] = owner  # before opening, so two openers can't race
                if loose and on_yield:
                    _loose[owner] = on_yield
            holder = None
    if holder:
        if move:  # it only found this device by a pattern: it moves, we retry shortly
            move()
            raise serial.SerialException(f"{port} is in use by {holder} (asked it to use another device)")
        raise serial.SerialException(f"{port} is in use by {holder}")
    try:
        return serial.serial_for_url(port, baudrate=baudrate, timeout=timeout, write_timeout=1.0,
                                     exclusive=True)
    except Exception:
        if owner:
            with _claims_lock:
                if _claims.get(_key(port)) == owner:
                    del _claims[_key(port)]
        raise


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
    """List serial ports on this machine (see :mod:`helios_gs.core.ports`)."""
    from .ports import describe_ports as _describe

    return _describe()
