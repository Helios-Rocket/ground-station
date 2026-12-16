"""Raw log write/read round trip, truncation tolerance, and replay transport."""

import os
import time

import pytest

from helios_gs.core.rawlog import MAGIC, RawLogWriter, read_raw_log
from helios_gs.core.transport import ReplayTransport, open_transport


def _write(path, chunks):
    w = RawLogWriter(path)
    for i, c in enumerate(chunks):
        w.write(i * 1_000_000, 1000.0 + i, c)
    w.close()


def test_round_trip_including_empty_and_binary(tmp_path):
    chunks = [b"hello\n", b"", bytes(range(256)), b"\x00" * 100_000]
    p = tmp_path / "a.hgsraw"
    _write(p, chunks)
    recs = list(read_raw_log(p))
    assert [r.data for r in recs] == chunks
    assert recs[2].t_mono_ns == 2_000_000 and recs[2].t_wall == 1002.0


def test_truncated_tail_is_tolerated(tmp_path):
    p = tmp_path / "a.hgsraw"
    _write(p, [b"one", b"two", b"three"])
    size = p.stat().st_size
    with open(p, "r+b") as f:
        f.truncate(size - 2)  # cut into last payload
    assert [r.data for r in read_raw_log(p)] == [b"one", b"two"]


def test_bad_magic(tmp_path):
    p = tmp_path / "bad"
    p.write_bytes(b"NOTMAGIC" + os.urandom(50))
    with pytest.raises(ValueError):
        list(read_raw_log(p))


def test_append_to_existing_does_not_duplicate_magic(tmp_path):
    p = tmp_path / "a.hgsraw"
    _write(p, [b"a"])
    _write(p, [b"b"])
    assert p.read_bytes().count(MAGIC) == 1
    assert [r.data for r in read_raw_log(p)] == [b"a", b"b"]


def test_replay_max_speed(tmp_path):
    p = tmp_path / "a.hgsraw"
    _write(p, [b"line%d\n" % i for i in range(1000)])
    t = open_transport(f"replay://{p}?speed=0")
    assert isinstance(t, ReplayTransport)
    assert t.finished.wait(5)
    data = b""
    while True:
        chunk = t.read(4096)
        if not chunk:
            break
        data += chunk
    t.close()
    assert data == b"".join(b"line%d\n" % i for i in range(1000))


def test_replay_respects_timing(tmp_path):
    p = tmp_path / "a.hgsraw"
    w = RawLogWriter(p)
    w.write(0, 0.0, b"a")
    w.write(200_000_000, 0.2, b"b")  # 200 ms later
    w.close()
    t = ReplayTransport(str(p), speed=1.0)
    t0 = time.monotonic()
    assert t.finished.wait(2)
    assert time.monotonic() - t0 >= 0.18
    t.close()
