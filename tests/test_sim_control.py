"""Sim transport controls: restart, pause, speed and seek of the simulated flight."""

import os
import time

import pytest

from helios_gs.sim import flight as F
from tests.conftest import wait_for


@pytest.fixture
def shared_demo():
    """The real shared (clocked) profiles, demo preset, instead of the test override."""
    F.reset_shared_profile(None)
    F.configure(preset="demo")
    yield
    F.configure()
    F.reset_shared_profile(None)


def test_sim_clock():
    c = F.SimClock()
    c.seek(10.0)
    assert 10.0 <= c.t() < 10.5
    c.pause()
    t = c.t()
    time.sleep(0.05)
    assert c.t() == t and c.paused
    c.resume()
    c.set_speed(10.0)
    time.sleep(0.1)
    assert c.t() > t + 0.5
    with pytest.raises(ValueError):
        c.set_speed(0)
    c.seek(-5)
    assert c.t() < 1.0  # clamped to the start


def test_transport_moves_every_stage_together(shared_demo):
    assert F.clock_info() is None and not F.active()
    sus, boo = F.shared_profile("sustainer"), F.shared_profile("booster")
    info = F.clock_info()
    assert info["phase"] == "pad" and info["t_flight"] < 0 and not info["paused"]
    assert {"liftoff", "apogee", "landing", "booster_landing"} <= set(info["events"])

    F.seek_flight(info["events"]["apogee"] - 1.0)
    info = F.clock_info()
    assert info["phase"] == "coast" and abs(info["t_flight"] - (info["events"]["apogee"] - 1.0)) < 0.3
    assert sus.now().alt_agl > 1000 and boo.now().t == pytest.approx(sus.now().t, abs=0.3)

    F.pause()
    a = sus.now().alt_agl
    time.sleep(0.05)
    assert sus.now().alt_agl == a and F.clock_info()["paused"]
    F.resume()
    F.set_speed(5.0)
    assert F.clock_info()["speed"] == 5.0
    F.restart()
    assert F.clock_info()["phase"] == "pad" and F.clock_info()["t"] < 1.0


def test_override_profile_gets_a_clock():
    # The autouse test profile (start-based) can still be scrubbed.
    F.seek_flight(2.0)
    assert abs(F.clock_info()["t_flight"] - 2.0) < 0.3
    F.pause()
    assert F.clock_info()["paused"]


def _station(make_station):
    gs = make_station([
        {"name": "fw", "type": "featherweight", "vehicle": "sustainer",
         "port": "sim://featherweight?stage=sustainer&rate=20"},
        {"name": "flight", "type": "flight_state", "rate_hz": 20},
        {"name": "report", "type": "report"},
    ], sim={"flight": "demo"}, location={"lat": 35.35, "lon": -117.81, "alt_m": 620.0})
    F.reset_shared_profile(None)  # after the station configured the sim: real shared profiles
    gs.start()
    return gs


def test_api_seek_points_the_mission_clock_at_liftoff(make_station, shared_demo):
    from helios_gs.ui.api import StationAPI

    gs = _station(make_station)
    api = StationAPI(gs)
    assert wait_for(lambda: api.sim_info() is not None, timeout=3)
    fl = gs.plugin("flight")
    apo = api.sim_info()["events"]["apogee"]
    api.sim_control("seek", apo - 3.0)
    assert wait_for(lambda: fl.mode == "flight" and fl.t0 is not None, timeout=3)
    assert abs((time.time() - fl.t0) - (apo - 3.0)) < 1.0
    assert wait_for(lambda: ((fl.latest.get("sustainer") or {}).get("alt_agl") or 0) > 1000, timeout=5)

    api.sim_control("restart")
    assert wait_for(lambda: fl.mode == "countdown" and not fl.event_log, timeout=3)
    assert fl.t0 - time.time() > 5  # demo: 10 s on the pad
    api.sim_control("pause")
    assert wait_for(lambda: fl.mode == "hold", timeout=3)
    api.sim_control("resume")
    assert wait_for(lambda: fl.mode == "countdown", timeout=3)
    with pytest.raises(ValueError):
        api.sim_control("rewind")


def test_api_without_sim_does_nothing(make_station, shared_demo):
    from helios_gs.ui.api import StationAPI

    gs = make_station([{"name": "flight", "type": "flight_state"}])
    gs.start()
    api = StationAPI(gs)
    assert api.sim_info() is None
    api.sim_control("restart")  # no simulated devices: ignored
    assert api.sim_info() is None


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_sim_panel(qtbot, make_station, shared_demo):
    pytest.importorskip("PySide6")
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_sim import SimPanel, fmt_t

    assert fmt_t(-12.04) == "T-12.0" and fmt_t(83.4) == "T+1:23.4"
    gs = _station(make_station)
    api = StationAPI(gs)
    assert wait_for(lambda: api.sim_info() is not None, timeout=3)
    p = SimPanel(api)
    qtbot.addWidget(p)
    p.resize(700, 260)
    p.show()
    p.refresh()
    assert p.restart.isEnabled() and "PAD" in p.clock.text()
    assert not p.jump_buttons["booster_landing"].isHidden()

    p.jump_buttons["apogee"].click()
    ev = p.info["events"]
    assert abs(p.info["t_flight"] - (ev["apogee"] - 5.0)) < 0.5
    p.play.click()
    assert p.info["paused"] and p.play.text() == "▶ Play" and "PAUSED" in p.clock.text()
    p.play.click()
    assert not p.info["paused"]

    p.speed.setCurrentIndex(p.speed.findData(5.0))
    p.speed.activated.emit(p.speed.currentIndex())
    assert p.info["speed"] == 5.0

    # Clicking the middle of the bar seeks there.
    x = p.bar.width() / 2
    target = p.bar.t_at(x)
    p.bar.seek.emit(target)
    assert abs(p.info["t_flight"] - target) < 1.0

    p.goto_t.setValue(-3.0)
    p.restart.click()
    assert p.info["t"] < 1.0
    p.grab()  # paints without error


def test_sim_panel_without_sim(qtbot, make_station, shared_demo):
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_sim import SimPanel

    gs = make_station([{"name": "flight", "type": "flight_state"}])
    p = SimPanel(StationAPI(gs))
    qtbot.addWidget(p)
    assert not p.restart.isEnabled() and "No simulated devices" in p.note.text()
    p.grab()
