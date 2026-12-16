"""System-level: config validation, external plugins, full-sim soak, lifecycle robustness."""

import threading
import time

import pytest
from pydantic import ValidationError

from helios_gs.core.config import AppConfig, load_config
from helios_gs.core.plugin import Plugin, State, resolve_plugin
from helios_gs.core.transport import FakeSerial
from helios_gs.sim import devices
from tests.conftest import wait_for


# ------------------------------------------------------------------ config
def test_duplicate_plugin_names_rejected():
    with pytest.raises(ValidationError, match="duplicate"):
        AppConfig.model_validate({"plugins": [{"name": "a", "type": "x"}, {"name": "a", "type": "y"}]})


@pytest.mark.parametrize("bad", ["", "a.b", "a*", "has space"])
def test_bad_plugin_names_rejected(bad):
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"plugins": [{"name": bad, "type": "x"}]})


def test_unknown_plugin_type_message_lists_known(make_station):
    with pytest.raises(KeyError, match="featherweight"):
        make_station([{"name": "a", "type": "nope"}])


def test_typo_in_serial_option_is_caught(make_station):
    with pytest.raises(ValidationError, match="baudrat"):
        make_station([{"name": "a", "type": "featherweight", "port": "x", "baudrat": 9600}])


def test_disabled_plugin_not_created(make_station):
    gs = make_station([{"name": "a", "type": "featherweight", "port": "x", "enabled": False}])
    assert gs.plugins == {}


def test_shipped_configs_validate():
    for path in ("config/sim.yaml", "config/launch.yaml"):
        cfg = load_config(path)
        for p in cfg.plugins:
            cls = resolve_plugin(p.type)
            cls.Options(**p.options)  # every option valid for its plugin


# ----------------------------------------------------------- external plugins
def test_external_plugins_by_module_path(make_station):
    gs = make_station([
        {"name": "mini", "type": "altos", "port": "sim://telebt?model=mini&rate=50"},
        {"name": "apogee", "type": "examples.my_plugins:ApogeeDetector", "drop_m": 5},
        {"name": "csv", "type": "examples.my_plugins:CsvLineSource", "port": "loop://"},
    ])
    ev = gs.bus.subscribe("event.apogee")
    tel = gs.bus.subscribe("telemetry.csv")
    gs.start()
    csv = gs.plugin("csv")
    assert csv.connected.wait(2)
    gs.send_command("csv", "raw", text="temp=21.5,mode=idle\n")  # loop:// echoes back
    assert wait_for(lambda: len(tel) == 1)
    assert tel.get().data == {"type": "csv", "temp": 21.5, "mode": "idle"}
    # Fast flight profile reaches apogee in ~50 s; fake it by injecting heights.
    for h in (100, 200, 300, 290):
        gs.bus.publish("telemetry.fake", {"height_m": h})
    assert wait_for(lambda: len(ev) == 1)
    assert ev.get().data["height_m"] == 300


def test_module_path_must_be_plugin():
    with pytest.raises(TypeError):
        resolve_plugin("examples.my_plugins:BaseModel")


# ---------------------------------------------------------------- robustness
def test_plugin_crash_in_run_is_contained(make_station):
    class Boom(Plugin):
        def run(self):
            raise RuntimeError("kaboom")

    gs = make_station([{"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"}])
    gs.plugins["boom"] = Boom("boom", gs.ctx)
    gs.start()
    assert wait_for(lambda: gs.plugin("boom").status.state is State.ERROR)
    assert wait_for(lambda: gs.plugin("fw").status.state is State.OK)


def test_plugin_failing_start_does_not_block_others(make_station):
    class BadStart(Plugin):
        def on_start(self):
            raise OSError("device busy")

    gs = make_station([{"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"}])
    gs.plugins["bad"] = BadStart("bad", gs.ctx)
    gs.start()
    assert gs.plugin("bad").status.state is State.ERROR
    assert wait_for(lambda: gs.plugin("fw").status.state is State.OK)


def test_status_published_periodically(make_station):
    gs = make_station([{"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=20"}])
    st = gs.bus.subscribe("status.*")
    gs.start()
    assert wait_for(lambda: any(m.topic == "status._bus" for m in st.drain()), timeout=3)


def test_start_stop_restart_cycles_leave_no_threads(make_station):
    base = threading.active_count()
    for _ in range(3):
        gs = make_station([
            {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=50"},
            {"name": "trk", "type": "tracker", "port": "sim://tracker"},
            {"name": "rec", "type": "jsonl_recorder"},
        ])
        gs.start()
        time.sleep(0.3)
        gs.stop()
    assert wait_for(lambda: threading.active_count() <= base + 1, timeout=5), threading.enumerate()


def test_device_spewing_garbage_without_newlines_is_bounded(make_station, monkeypatch):
    class Garbage(FakeSerial):
        def __init__(self, params, timeout):
            super().__init__(timeout)
            threading.Thread(target=self._spew, daemon=True).start()

        def _spew(self):
            import os
            while self.is_open:
                self.feed(os.urandom(65536).replace(b"\n", b"x"))
                time.sleep(0.005)

    monkeypatch.setitem(devices.SIM_DEVICES, "garbage", Garbage)
    gs = make_station([{"name": "g", "type": "featherweight", "port": "sim://garbage",
                        "max_line": 4096, "publish_frames": False}])
    gs.start()
    time.sleep(1.0)
    p = gs.plugin("g")
    assert p.status.counters.get("rx_bytes", 0) > 1_000_000
    assert p.status.counters.get("packets", 0) == 0  # nothing parsed, nothing crashed
    assert p.status.state is State.WAITING  # garbage never counts as healthy data


@pytest.mark.stress
def test_full_station_soak_high_rates(make_station):
    """Everything at once, at elevated rates, for 6 s: no drops, no errors, all healthy."""
    gs = make_station([
        {"name": "raw", "type": "raw_recorder"},
        {"name": "rec", "type": "jsonl_recorder"},
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=50"},
        {"name": "flood", "type": "featherweight", "port": "sim://flood?rate=5000", "publish_frames": False},
        {"name": "ap", "type": "apro", "port": "sim://apro?rate=1000&noise=3"},
        {"name": "mega", "type": "altos", "port": "sim://telebt?model=mega&rate=200"},
        {"name": "mini", "type": "altos", "port": "sim://telebt?model=mini&rate=200"},
        {"name": "cam1", "type": "video", "device": "sim", "width": 640, "height": 360, "fps": 30},
        {"name": "cam2", "type": "video", "device": "sim", "width": 640, "height": 360, "fps": 30},
        {"name": "ta", "type": "tracker", "port": "sim://tracker?rate=50", "start_mode": "auto",
         "location": {"lat": 32.98, "lon": -106.98, "alt_m": 1400}},
        {"name": "aim", "type": "autoaim", "trackers": ["ta"], "rate_hz": 20},
    ])
    # A UI-like consumer draining everything.
    ui = gs.bus.subscribe("*", maxsize=200_000)
    gs.start()
    gs.send_command("ta", "enable")
    end = time.monotonic() + 6
    seen = 0
    while time.monotonic() < end:
        seen += len(ui.drain())
        time.sleep(0.05)
    snap = gs.snapshot()
    gs.stop()
    rate = seen / 6
    print(f"soak: {seen:,} msgs ({rate:,.0f}/s) published={gs.bus.published:,} "
          f"dropped={gs.bus.total_dropped()}")
    assert gs.bus.total_dropped() == 0
    for name, s in snap.items():
        assert s["state"] == "ok", (name, s)
    for name in ("fw", "flood", "ap", "mega", "mini"):
        c = snap[name]["counters"]
        assert c.get("packets", 0) > 100, (name, c)
    assert snap["cam1"]["counters"].get("dropped_record_frames", 0) == 0
    assert (gs.session_dir / "video" / "cam2_001.mp4").stat().st_size > 10_000


def test_export_tool(make_station):
    import csv as _csv

    from helios_gs.tools.export import main as export_main

    gs = make_station([
        {"name": "raw", "type": "raw_recorder"},
        {"name": "rec", "type": "jsonl_recorder"},
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=50"},
    ])
    gs.start()
    time.sleep(0.5)
    gs.stop()
    assert export_main([str(gs.session_dir), "--raw"]) == 0
    out = gs.session_dir / "export"
    rows = list(_csv.DictReader(open(out / "position.fw.csv")))
    assert rows and {"t", "lat", "lon", "alt_m"} <= set(rows[0])
    assert (out / "raw" / "fw.bin").read_bytes().count(b"@ GPS_STAT") >= 10


def test_sim_rate_override(make_station):
    from helios_gs.core.app import GroundStation
    from helios_gs.sim import devices

    cfg = AppConfig.model_validate({"sim": {"rate_hz": 200}, "plugins": [
        {"name": "fw", "type": "featherweight", "port": "sim://featherweight?rate=1"},
        {"name": "trk", "type": "tracker", "port": "sim://tracker?rate=10"}]})
    gs = GroundStation(cfg)
    assert devices.RATE_OVERRIDE == 200
    gs2 = make_station([{"name": "x", "type": "serial_lines", "port": "loop://"}])
    assert gs2 and devices.RATE_OVERRIDE is None  # a new station resets it
    def rate(name, params):
        dev = devices.create_sim_device(name, params)
        dev.close()  # stops the simulator thread
        return dev.rate

    devices.set_rate_override(200)
    assert rate("featherweight", {"rate": "1"}) == 200
    assert rate("tracker", {"rate": "10"}) == 10  # not flight data: unaffected
    devices.set_rate_override(None)
    assert rate("featherweight", {"rate": "1"}) == 1
    del gs


def test_ui_and_sim_settings_validated():
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"ui_settings": {"plot_hz": 0}})
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"sim": {"rate_hz": -5}})
