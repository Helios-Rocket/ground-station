"""Flight report: written when everything that flew has landed, or on demand."""

import time
from html.parser import HTMLParser

from tests.conftest import wait_for


class _Check(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.text = [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)

    def handle_data(self, data):
        self.text.append(data)


def fly(gs, t0):
    pub = gs.bus.publish
    pub("mission.flight", {"mode": "flight", "t0": t0, "events": [],
                           "plan": [{"event": "apogee", "t": 40.0, "vehicle": "sustainer"}]}, source="flight")
    for i in range(30):
        for v, scale in (("sustainer", 1.0), ("booster", 0.2)):
            alt = 24_000 * scale * min(1, i / 15) * (1 if i < 15 else max(0, (30 - i) / 15))
            pub(f"vehicle.{v}", {"phase": "coast", "alt_agl": alt, "speed": 600 * scale * (1 - i / 30),
                                 "mach": 1.9 * scale, "accel": 120.0 * scale, "lat": 35.35 + i * 1e-4,
                                 "lon": -117.81, "downrange_m": i * 11.0}, source="flight")
        time.sleep(0.03)
    for v in ("sustainer", "booster"):
        pub("event.flight", {"vehicle": v, "event": "liftoff", "t_plus": 0.0, "alt_agl": 0}, source="flight")
    pub("event.flight", {"vehicle": "sustainer", "event": "apogee", "t_plus": 41.3, "alt_agl": 24_000.0},
        source="flight")
    pub("event.milestone", {"vehicle": "sustainer", "label": "Higher than Mt. Everest", "t_plus": 20.0},
        source="ms")
    counters = {"packets": 1000, "crc_errors": 12}
    pub("status.radio_s", {"vehicle": "sustainer", "type": "x", "counters": counters}, source="station")
    pub("event.flight", {"vehicle": "sustainer", "event": "landing", "t_plus": 400.0}, source="flight")


def test_report_written_when_all_landed(make_station):
    gs = make_station([{"name": "report", "type": "report", "units": "imperial"}],
                      location={"lat": 35.35, "lon": -117.81, "alt_m": 600.0})
    gs.start()
    rep = gs.plugin("report")
    fly(gs, time.time() - 1)
    time.sleep(0.3)
    assert rep.written is None  # booster has not landed yet
    landing = {"vehicle": "booster", "event": "landing", "t_plus": 300.0}
    gs.bus.publish("event.flight", landing, source="flight")
    assert wait_for(lambda: rep.written is not None, timeout=3)
    page = rep.written.read_text()
    p = _Check()
    p.feed(page)
    text = " ".join(p.text)
    assert p.tags.count("svg") == 2 and "polyline" in p.tags
    assert "78,740 ft" in text  # 24 km apogee, in feet
    assert "T+41.3 s" in text and "T+40.0 s" in text and "+1.3 s" in text  # actual vs plan
    assert "Higher than Mt. Everest" in text
    assert "98.8%" in text  # radio link: 12 bad of 1000
    assert "From the pad" in text and "SUSTAINER" in text and "landed" in text
    assert "<script" not in page  # self-contained, nothing to run


def test_report_on_command_and_on_stop(make_station, tmp_path):
    gs = make_station([{"name": "report", "type": "report", "on_landing": False, "units": "metric"}])
    gs.start()
    rep = gs.plugin("report")
    gs.bus.publish("cmd.report", {"cmd": "generate"}, source="ui")
    assert wait_for(lambda: rep.written is not None, timeout=3)  # works even with no flight
    assert "No data." in rep.written.read_text()
    rep.written.unlink()
    rep.written = None
    gs.bus.publish("event.flight", {"vehicle": "sustainer", "event": "liftoff", "t_plus": 0.0}, source="f")
    assert wait_for(lambda: rep.events, timeout=3)
    gs.stop()
    assert rep.written is not None and rep.written.exists()
