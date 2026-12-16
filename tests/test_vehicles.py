"""Two-stage support: vehicle tagging, manifest, per-stage auto-aim, stage simulation."""

import json

import pytest
from pydantic import ValidationError

from helios_gs.core.config import AppConfig
from helios_gs.sim.flight import FlightProfile
from helios_gs.ui.api import StationAPI
from tests.conftest import wait_for

SITE = {"lat": 32.99, "lon": -106.97, "alt_m": 1400.0}


def test_vehicle_values_validated():
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"plugins": [{"name": "a", "type": "x", "vehicle": "stage3"}]})
    cfg = AppConfig.model_validate({"plugins": [{"name": "a", "type": "x", "vehicle": "booster"}]})
    assert cfg.plugins[0].vehicle == "booster" and "vehicle" not in cfg.plugins[0].options


def test_vehicle_in_status_api_and_manifest(make_station):
    gs = make_station([
        {"name": "s_fw", "type": "featherweight", "port": "sim://featherweight", "vehicle": "sustainer"},
        {"name": "obs", "type": "obs", "vehicle": "ground", "password": "hunter2",
         "stream_key": "abcd-efgh"},
        {"name": "plain", "type": "serial_lines", "port": "loop://"},
    ])
    gs.start()
    snap = gs.snapshot()
    assert snap["s_fw"]["vehicle"] == "sustainer" and snap["plain"]["vehicle"] is None
    api = StationAPI(gs)
    assert api.label("s_fw") == "SUSTAINER · s_fw" and api.label("s_fw.gs").startswith("SUSTAINER")
    assert api.label("obs") == "obs" and api.label("plain") == "plain"
    text = (gs.session_dir / "manifest.json").read_text()
    m = json.loads(text)
    by_name = {p["name"]: p for p in m["plugins"]}
    assert by_name["s_fw"]["vehicle"] == "sustainer"
    assert "hunter2" not in text and "abcd-efgh" not in text  # secrets never written
    assert by_name["obs"]["options"]["password"] == "***"


def _trk(name, vehicle):
    return {"name": name, "type": "tracker", "port": "sim://tracker?slew=360&rate=50",
            "location": SITE, "start_mode": "auto", "vehicle": vehicle}


def test_each_tracker_follows_its_own_stage(make_station):
    gs = make_station([
        _trk("trk_s", "sustainer"), _trk("trk_b", "booster"),
        {"name": "aim_s", "type": "autoaim", "trackers": ["trk_s"], "rate_hz": 20,
         "sources": ["position.sus"], "vehicle": "sustainer"},
        {"name": "aim_b", "type": "autoaim", "trackers": ["trk_b"], "rate_hz": 20,
         "sources": ["position.boo"], "vehicle": "booster"},
    ])
    gs.start()
    s, b = gs.plugin("trk_s"), gs.plugin("trk_b")
    assert s.connected.wait(2) and b.connected.wait(2)
    gs.send_command("trk_s", "enable")
    gs.send_command("trk_b", "enable")
    assert wait_for(lambda: s.state["device_state"] == "enabled" and b.state["device_state"] == "enabled")
    # After separation: sustainer high and north, booster low and east.
    for _ in range(3):
        gs.bus.publish("position.sus", {"lat": 33.00, "lon": -106.97, "alt_m": 6400.0})
        gs.bus.publish("position.boo", {"lat": 32.99, "lon": -106.96, "alt_m": 1900.0})
    assert wait_for(lambda: s.state["target"] and b.state["target"])
    az_s, el_s = s.state["target"]
    az_b, el_b = b.state["target"]
    assert az_s == pytest.approx(0, abs=1) and el_s > 70
    assert az_b == pytest.approx(90, abs=1) and el_b < 30
    assert not gs.plugin("aim_s").vehicle_warnings and not gs.plugin("aim_b").vehicle_warnings


def test_autoaim_warns_on_cross_stage_sources(make_station):
    gs = make_station([
        {"name": "boo_mega", "type": "altos", "port": "sim://telebt", "vehicle": "booster"},
        {"name": "sus_fw", "type": "featherweight", "port": "sim://featherweight", "vehicle": "sustainer"},
        _trk("trk_s", "sustainer"),
        {"name": "aim", "type": "autoaim", "trackers": ["trk_s"], "sources": ["position.*"],
         "vehicle": "sustainer"},
        {"name": "aim_wrong", "type": "autoaim", "trackers": ["trk_s"], "sources": ["position.sus_fw"],
         "vehicle": "booster"},
        {"name": "aim_missing", "type": "autoaim", "trackers": ["nope"]},
    ])
    gs.start()
    w = gs.plugin("aim").vehicle_warnings
    assert len(w) == 1 and "position.boo_mega" in w[0] and "booster" in w[0]
    assert any("assigned to the sustainer" in x for x in gs.plugin("aim_wrong").vehicle_warnings)
    assert gs.plugin("aim_missing").vehicle_warnings == ["tracker 'nope' is not configured"]


def test_shipped_configs_pair_trackers_with_own_stage():
    from helios_gs.core.app import GroundStation
    from helios_gs.core.config import load_config

    for path in ("config/sim.yaml", "config/launch.yaml"):
        cfg = load_config(path)
        assert all(p.vehicle for p in cfg.plugins), f"{path}: every plugin needs a vehicle"
        gs = GroundStation(cfg)
        for p in gs.plugins.values():
            if p.type_name == "autoaim":
                p.ctx.app = gs
                assert p.check_vehicles() == [], (path, p.name)


def test_sim_stages_identical_until_separation_then_diverge():
    b = FlightProfile(stage="booster", pad_s=0)
    s = FlightProfile(stage="sustainer", pad_s=0)
    for t in (0.5, 1.5, 2.9):
        assert b.at(t).alt_agl == pytest.approx(s.at(t).alt_agl)
        assert b.at(t).lat == pytest.approx(s.at(t).lat)
    assert s.apogee > 3 * b.apogee
    late = s.t_apogee + 30
    assert abs(s.at(late).lon - b.at(late).lon) > 1e-4
    assert b.at(b.t_landed + 1).phase == "landed"
    phases = {s.at(t / 10).phase for t in range(0, int(s.t_landed * 10), 5)}
    assert {"boost", "coast", "drogue", "main"} <= phases


def test_shared_stages_loop_together():
    from helios_gs.sim import flight

    flight.reset_shared_profile(None)
    try:
        flight.configure(preset="demo")
        s, b = flight.shared_profile("sustainer"), flight.shared_profile("booster")
        assert s.period == b.period and s.start == b.start
        assert b.t_landed < s.t_landed  # booster lands first, then waits for the next loop
        assert b.at(s.pad_s + s.t_landed - 1).phase == "landed"
    finally:
        flight.configure()
        flight.reset_shared_profile(None)


def test_far80k_profile_is_realistic():
    from helios_gs.sim.flight import FAR_SITE, FlightProfile

    s = FlightProfile(stage="sustainer", preset="far80k")
    b = FlightProfile(stage="booster", preset="far80k")
    assert s.apogee / 0.3048 == pytest.approx(80_000, rel=0.03)
    assert 1.5 < s.max_mach < 3.5 and b.apogee < s.apogee / 4
    st = s.at(s.pad_s + s.t_apogee)
    assert st.lat == pytest.approx(FAR_SITE[0], abs=0.3) and st.lon == pytest.approx(FAR_SITE[1], abs=0.3)
    ev = s.events()
    order = ["liftoff", "burnout", "ignition", "burnout2", "apogee", "main", "landing"]
    assert [ev[k] for k in order] == sorted(ev[k] for k in order)
    # Attitude: near-vertical off the rail, pitched over near apogee, inverted-ish under drogue.
    assert s.at(s.pad_s + 1).tilt < 10
    assert s.at(s.pad_s + s.t_apogee - 1).tilt > 45
    assert s.at(s.pad_s + s.t_apogee + 20).tilt > 120
    assert (s.at(s.pad_s + 2).roll != s.at(s.pad_s + 3).roll)  # spinning
    with pytest.raises(ValueError):
        FlightProfile(preset="nope")
