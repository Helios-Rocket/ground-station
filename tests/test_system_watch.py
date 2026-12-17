"""System watch: disk space / recording time left, battery, alerts."""

from collections import namedtuple

from helios_gs.services.system import GB, fmt_duration, read_battery
from tests.conftest import wait_for

DU = namedtuple("DU", "total used free")


def watch(make_station, **opts):
    gs = make_station([{"name": "sys", "type": "system", "period_s": 3600, **opts},
                       {"name": "ann", "type": "announcer", "engine": "none"}])
    alerts = gs.bus.subscribe("event.alert")
    gs.start()
    w = gs.plugin("sys")
    w.alerted.clear()
    alerts.drain()  # whatever this machine's real disk/battery said at start-up
    return gs, w, gs.plugin("ann"), alerts


def test_fmt_duration_and_battery_reader_is_safe():
    assert fmt_duration(65 * 60) == "1 h 05 min" and fmt_duration(14 * 60) == "14 min"
    assert fmt_duration(5 * 86400) == "5 days"
    b = read_battery()  # whatever this machine has: None or (pct, on_ac)
    assert b is None or (0 <= b[0] <= 100 and isinstance(b[1], bool))


def test_disk_rate_and_recording_time_left(make_station):
    gs, w, ann, alerts = watch(make_station)
    w.battery_reader = lambda: None
    disk = {"used": 100 * GB, "free": 500 * GB}
    w.disk_reader = lambda: DU(1000 * GB, disk["used"], disk["free"])
    w.samples.clear()
    w.check(now=1000.0)
    assert w.status.state.value == "ok" and w.info["record_left_s"] is None  # no rate yet
    # 30 s later, 1.5 GB more written: 50 MB/s, so 30 GB lasts ~10 min -> critical.
    disk.update(used=disk["used"] + int(1.5 * GB), free=30 * GB)
    info = w.check(now=1030.0)
    assert 590 < info["record_left_s"] < 640 and info["disk_rate_mbps"] > 400
    assert w.status.state.value == "error" and "recording left" in w.status.detail
    msgs = [m.data for m in alerts.drain()]
    assert msgs and msgs[-1]["level"] == "crit" and msgs[-1]["text"].startswith("Disk almost full")
    w.check(now=1031.0)  # same problem: no second alert
    assert wait_for(lambda: ann.spoken and ann.spoken[-1].startswith("Warning. Disk almost full"), timeout=3)
    assert not alerts.drain()
    # Writing stops and space is fine: back to OK.
    w.samples.clear()
    disk.update(free=300 * GB)
    w.check(now=2000.0)
    assert w.status.state.value == "ok" and w.status.detail.startswith("disk 300 GB free")


def test_battery_levels(make_station):
    gs, w, ann, alerts = watch(make_station)
    w.disk_reader = lambda: DU(1000 * GB, 1 * GB, 900 * GB)
    w.battery_reader = lambda: (80.0, True)
    w.check()
    assert w.status.state.value == "ok" and "battery 80% on AC" in w.status.detail
    w.battery_reader = lambda: (79.0, False)  # unplugged: an alert, but still GO
    w.check()
    assert w.status.state.value == "ok"
    assert [m.data["level"] for m in alerts.drain()] == ["info"]
    w.battery_reader = lambda: (30.0, False)
    w.check()
    assert w.status.state.value == "waiting" and "battery low" in w.status.detail
    w.battery_reader = lambda: (9.0, False)
    w.check()
    assert w.status.state.value == "error"
    texts = [m.data["text"] for m in alerts.drain()]
    assert texts[-1] == "Battery critical: 9%, plug in now."
    w.battery_reader = lambda: (9.0, True)  # plugged back in
    w.check()
    assert w.status.state.value == "ok"
