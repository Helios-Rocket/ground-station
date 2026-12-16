"""Message bus: correctness, wildcard routing, drop policy, and concurrency stress."""

import threading
import time

import pytest

from helios_gs.core.bus import MessageBus, SubscriptionWorker


def test_wildcard_routing():
    bus = MessageBus()
    tel = bus.subscribe("telemetry.*")
    allsub = bus.subscribe("*")
    fw = bus.subscribe("telemetry.fw_*", "position.fw_*")
    bus.publish("telemetry.fw_nose", 1)
    bus.publish("telemetry.altos", 2)
    bus.publish("position.fw_nose", 3)
    bus.publish("raw.fw_nose", b"x")
    assert [m.data for m in tel.drain()] == [1, 2]
    assert [m.data for m in fw.drain()] == [1, 3]
    assert len(allsub.drain()) == 4


def test_subscribe_after_publish_invalidates_route_cache():
    bus = MessageBus()
    bus.publish("a.b", 1)  # caches empty route for a.b
    s = bus.subscribe("a.*")
    bus.publish("a.b", 2)
    assert [m.data for m in s.drain()] == [2]
    s.close()
    bus.publish("a.b", 3)
    assert s.drain() == []


def test_drop_oldest_when_full():
    bus = MessageBus()
    s = bus.subscribe("x", maxsize=3)
    for i in range(10):
        bus.publish("x", i)
    assert [m.data for m in s.drain()] == [7, 8, 9]
    assert s.dropped == 7
    assert bus.total_dropped() == 7


def test_get_timeout_returns_none():
    bus = MessageBus()
    s = bus.subscribe("x")
    t0 = time.monotonic()
    assert s.get(timeout=0.05) is None
    assert time.monotonic() - t0 >= 0.04


def test_close_wakes_blocked_consumer():
    bus = MessageBus()
    s = bus.subscribe("x")
    out = []
    t = threading.Thread(target=lambda: out.append(s.get(timeout=5)))
    t.start()
    time.sleep(0.05)
    s.close()
    t.join(1)
    assert not t.is_alive() and out == [None]


def test_empty_pattern_rejected():
    with pytest.raises(ValueError):
        MessageBus().subscribe()


def test_worker_survives_handler_exception_and_flushes_tail():
    bus = MessageBus()
    got = []

    def handler(msgs):
        for m in msgs:
            if m.data == "boom":
                raise RuntimeError("bad")
            got.append(m.data)

    w = SubscriptionWorker(bus.subscribe("t"), handler, name="w", batch=1)
    w.start()
    bus.publish("t", "boom")
    for i in range(100):
        bus.publish("t", i)
    w.stop()
    assert w.errors == 1
    assert got == list(range(100))


@pytest.mark.stress
def test_many_publishers_many_subscribers_no_loss():
    """8 publisher threads x 25k msgs, 4 subscribers: every message delivered in per-publisher order."""
    bus = MessageBus()
    n_pub, n_msgs = 8, 25_000
    subs = [bus.subscribe("data.*", maxsize=10**7) for _ in range(4)]

    def pub(k):
        for i in range(n_msgs):
            bus.publish(f"data.p{k}", (k, i))

    threads = [threading.Thread(target=pub, args=(k,)) for k in range(n_pub)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    dt = time.perf_counter() - t0
    total = n_pub * n_msgs
    for s in subs:
        msgs = s.drain()
        assert len(msgs) == total and s.dropped == 0
        last = {}
        for m in msgs:
            k, i = m.data
            assert i == last.get(k, -1) + 1
            last[k] = i
    rate = total / dt
    print(f"bus throughput: {rate:,.0f} msg/s with 4 subscribers")
    assert rate > 50_000  # generous floor; typically several hundred k/s


@pytest.mark.stress
def test_slow_consumer_does_not_block_publisher():
    bus = MessageBus()
    slow = bus.subscribe("x", maxsize=100)  # never consumed
    t0 = time.perf_counter()
    for i in range(200_000):
        bus.publish("x", i)
    assert time.perf_counter() - t0 < 5
    assert slow.dropped == 200_000 - 100
