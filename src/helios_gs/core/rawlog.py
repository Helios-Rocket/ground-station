"""Lossless raw byte log format (``*.hgsraw``).

Layout::

    MAGIC (8 bytes: b"HGSRAW1\\n")
    repeated records:
        struct "<qdI": t_mono_ns (int64), t_wall (float64), length (uint32)
        <length> bytes of payload, exactly as read from the device

The format is append-only and self-delimiting, so a file truncated by a
crash or power loss is still readable up to the last complete record.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

MAGIC = b"HGSRAW1\n"
_HDR = struct.Struct("<qdI")
MAX_RECORD = 64 * 1024 * 1024  # sanity bound when reading a corrupted file


@dataclass(slots=True)
class RawRecord:
    t_mono_ns: int
    t_wall: float
    data: bytes


class RawLogWriter:
    """Appends records to a raw log. Not thread-safe; one writer thread per file."""

    def __init__(self, path: Path, buffering: int = 1 << 20):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists() or self.path.stat().st_size == 0
        self._f: BinaryIO = open(self.path, "ab", buffering=buffering)
        if new:
            self._f.write(MAGIC)
        self.bytes_written = 0
        self.records = 0

    def write(self, t_mono_ns: int, t_wall: float, data: bytes) -> None:
        self._f.write(_HDR.pack(t_mono_ns, t_wall, len(data)))
        self._f.write(data)
        self.bytes_written += _HDR.size + len(data)
        self.records += 1

    def flush(self) -> None:
        self._f.flush()

    def close(self) -> None:
        if not self._f.closed:
            self._f.flush()
            self._f.close()


def read_raw_log(path: str | Path) -> Iterator[RawRecord]:
    """Yield records from a raw log, stopping quietly at a truncated tail."""
    with open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path} is not a helios raw log")
        while True:
            hdr = f.read(_HDR.size)
            if len(hdr) < _HDR.size:
                return
            t_mono, t_wall, n = _HDR.unpack(hdr)
            if n > MAX_RECORD:
                return  # corrupted length; stop rather than allocate GBs
            data = f.read(n)
            if len(data) < n:
                return
            yield RawRecord(t_mono, t_wall, data)
