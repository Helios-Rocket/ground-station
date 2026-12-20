"""Serial devices: identity matching for presets, live port switching, writing the config."""

import os
import time

import pytest

from helios_gs.core import ports as P

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TEENSY = dict(vid=0x16C0, pid=0x0483, serial_number="8232730", manufacturer="Teensyduino",
              product="Dual Serial", description="Dual Serial", hwid="USB VID:PID=16C0:0483")


def port(device, **kw):
    return {"device": device, "name": device.rsplit("/", 1)[-1], **kw}


def test_resolve_follows_the_device_not_the_path():
    fw = port("/dev/cu.usbserial-0001", vid=0x10C4, pid=0xEA60, serial_number="0001",
              manufacturer="Silicon Labs", product="CP2102 USB to UART")
    entry = P.identity(fw)
    # Replugged into another socket: new path, same serial number.
    moved = {**fw, "device": "/dev/cu.usbserial-0042"}
    assert P.resolve(entry, [moved]) == ("/dev/cu.usbserial-0042", "serial number")
    assert P.resolve(entry, []) == (None, "not plugged in")
    # URLs are used as written.
    assert P.resolve("sim://featherweight", []) == ("sim://featherweight", "as written")


def test_resolve_tells_the_two_ports_of_one_device_apart():
    a = port("/dev/cu.usbmodem82327301", location="1-1:1.0", interface="if0", **TEENSY)
    b = port("/dev/cu.usbmodem82327303", location="1-1:1.2", interface="if2", **TEENSY)
    ea, eb = P.identity(a, [a, b]), P.identity(b, [a, b])
    assert P.resolve(eb, [a, b])[0] == b["device"]
    assert P.resolve(ea, [b, a])[0] == a["device"]
    # macOS gives no USB location: the port order within the device decides.
    na, nb = ({k: v for k, v in x.items() if k not in ("location", "interface")} for x in (a, b))
    ea, eb = P.identity(na, [na, nb]), P.identity(nb, [na, nb])
    a2, b2 = {**na, "device": "/dev/cu.usbmodem901"}, {**nb, "device": "/dev/cu.usbmodem903"}
    assert P.resolve(eb, [a2, b2])[0] == b2["device"] and P.resolve(ea, [a2, b2])[0] == a2["device"]
    assert P.resolve(eb, [a2]) == (None, "only 1 of the device's 2 ports are present")


def test_same_path_and_summary():
    assert P.same_path("/dev/tty.usbmodem1", "/dev/cu.usbmodem1")
    assert P.find("/dev/tty.usbmodem1", [port("/dev/cu.usbmodem1")])["device"] == "/dev/cu.usbmodem1"
    s = P.summary(port("/dev/cu.usbmodem82327301", **TEENSY))
    assert "Dual Serial (Teensyduino)" in s and "SN 8232730" in s and "16C0:0483" in s


def test_write_port_keeps_comments(tmp_path):
    cfg = tmp_path / "launch.yaml"
    cfg.write_text(
        "plugins:\n"
        "  - name: sustainer_fw               # tracker\n"
        "    vehicle: sustainer\n"
        "    port: COM_TBD                    # TODO\n"
        "  - name: sustainer_winter\n"
        "    type: apro\n"
        "    port: COM_TBD\n"
        "  - {name: inline, type: serial_lines, port: x}\n")
    assert P.write_port_to_config(cfg, "sustainer_winter", "/dev/cu.usbmodem1")
    assert P.write_port_to_config(cfg, "sustainer_fw", "hwgrep://CP210|FT232")
    assert not P.write_port_to_config(cfg, "missing", "x")
    assert not P.write_port_to_config(cfg, "inline", "y")  # flow style: left alone
    text = cfg.read_text()
    assert "    port: /dev/cu.usbmodem1\n" in text
    assert '    port: "hwgrep://CP210|FT232"                    # TODO\n' in text
    assert "# tracker" in text and text.count("COM_TBD") == 0


def test_set_port_switches_a_running_source(make_station):
    gs = make_station([{"name": "s", "type": "serial_lines", "vehicle": "ground",
                        "port": "/dev/does-not-exist", "reconnect_s": 30}])
    gs.start()
    src = gs.plugin("s")
    time.sleep(0.3)
    assert not src.connected.is_set()
    from helios_gs.ui.api import StationAPI

    api = StationAPI(gs)
    assert api.serial_inputs() == [{"name": "s", "vehicle": "ground", "type": "serial_lines",
                                    "port": "/dev/does-not-exist"}]
    api.set_port("s", "loop://")  # no 30 s wait: switches at once
    deadline = time.monotonic() + 3
    while not src.connected.is_set() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert src.connected.is_set() and src.opts.port == "loop://"


def test_devices_panel_presets(qtbot, make_station, tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QSettings

    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_devices import DevicesPanel

    a = port("/dev/cu.usbmodem82327301", location="1-1:1.0", **TEENSY)
    b = port("/dev/cu.usbmodem82327303", location="1-1:1.2", **TEENSY)
    listed = [a, b]
    monkeypatch.setattr(StationAPI, "serial_ports", staticmethod(lambda: list(listed)))
    gs = make_station([{"name": "pkt", "type": "serial_lines", "vehicle": "sustainer", "port": a["device"]},
                       {"name": "ctl", "type": "serial_lines", "vehicle": "sustainer", "port": b["device"]}])
    gs.start()
    api = StationAPI(gs)
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat)
    p = DevicesPanel(api)
    qtbot.addWidget(p)
    p.attach_settings(settings)
    assert p.devices.rowCount() == 2 and p.devices.item(0, 7).text() == "pkt"
    assert "Dual Serial" in p.combos["pkt"].currentText()
    p.save_preset("Launch")
    p.autoload.setChecked(True)

    # Next boot: the OS numbered the ports differently and the config is stale.
    a2, b2 = {**a, "device": "/dev/cu.usbmodem9"}, {**b, "device": "/dev/cu.usbmodem11"}
    listed[:] = [a2, b2]
    p2 = DevicesPanel(api)
    qtbot.addWidget(p2)
    p2.attach_settings(settings)  # applies "Launch" at startup
    qtbot.waitUntil(lambda: gs.plugin("pkt").opts.port == a2["device"]
                    and gs.plugin("ctl").opts.port == b2["device"], timeout=3000)
    listed[:] = [a2]
    assert p2.apply_preset("Launch") and "ports are present" in p2.status.text()


def test_devices_panel_choose_again_after_unplug(qtbot, make_station, monkeypatch):
    """Choose a device, unplug it, plug another, rescan: the new one is listed and can be chosen.

    The box kept focus after the first choice, and focus froze its list for good.
    """
    pytest.importorskip("PySide6")
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_devices import DevicesPanel

    a = port("/dev/cu.usbmodem1", **TEENSY)
    b = port("/dev/cu.usbserial-B", vid=0x0403, pid=0x6015, manufacturer="FTDI", serial_number="B1")
    c = port("/dev/cu.usbserial-C", vid=0x0403, pid=0x6015, manufacturer="FTDI", serial_number="C1")
    listed = [a, b]
    monkeypatch.setattr(StationAPI, "serial_ports", staticmethod(lambda: list(listed)))
    gs = make_station([{"name": "rx", "type": "serial_lines", "port": "/dev/none"}])
    gs.start()
    p = DevicesPanel(StationAPI(gs))
    qtbot.addWidget(p)
    p.show()
    combo = p.combos["rx"]
    monkeypatch.setattr(combo.lineEdit(), "hasFocus", lambda: True)  # as after a click

    def choose(dev):
        i = combo.findData(dev)
        assert i >= 0, f"{dev} not listed: {[combo.itemData(k) for k in range(combo.count())]}"
        combo.setCurrentIndex(i)
        combo.activated.emit(i)

    choose(b["device"])
    qtbot.waitUntil(lambda: gs.plugin("rx").opts.port == b["device"], timeout=3000)
    listed[:] = [a, c]  # b unplugged, c plugged in
    p.rescan(force=True, user=True)
    assert combo.itemText(0).startswith("(none") and "not plugged in" in combo.itemText(1)
    choose(c["device"])
    qtbot.waitUntil(lambda: gs.plugin("rx").opts.port == c["device"], timeout=3000)
    # Rescan pressed with nothing changed still refreshes; a half-typed entry survives a timed scan.
    combo.lineEdit().setText("sim://")
    combo.lineEdit().setModified(True)
    listed.append(b)
    p.rescan(force=True)
    assert combo.currentText() == "sim://"
    # "(none)" unassigns: the input holds no device and says so.
    p.rescan(force=True, user=True)
    choose("none")
    qtbot.waitUntil(lambda: gs.plugin("rx").status.detail == "no port chosen", timeout=3000)
    p.rescan(force=True, user=True)
    assert combo.currentIndex() == 0
    p.rescan(force=True)  # still held, and still pending
    p.rescan(force=True, user=True)
    assert combo.findData(b["device"]) >= 0


def test_one_input_per_device(make_station, monkeypatch):
    """Two inputs never read one device: a fixed path is refused, hwgrep:// takes the next one.

    A loose hwgrep (CP210x) let the Featherweight input open the tracker's port too, and
    both lost data ("device reports readiness to read but returned no data").
    """
    import os
    import time
    from types import SimpleNamespace

    from serial.tools import list_ports

    from helios_gs.core import transport

    ptys = []
    for _ in range(2):
        master, slave = os.openpty()
        ptys.append((master, os.ttyname(slave), slave))
    paths = sorted(p for _, p, _ in ptys)
    monkeypatch.setattr(list_ports, "grep", lambda rx: [SimpleNamespace(device=p) for p in paths])
    gs = make_station([
        {"name": "first", "type": "serial_lines", "port": "hwgrep://CP210", "reconnect_s": 0.2},
        {"name": "second", "type": "serial_lines", "port": "hwgrep://CP210", "reconnect_s": 0.2},
        {"name": "third", "type": "serial_lines", "port": paths[0], "reconnect_s": 0.2},
    ])
    gs.start()
    try:
        a, b, c = (gs.plugin(n) for n in ("first", "second", "third"))
        # "third" names paths[0] outright: it gets it; the patterns share out the rest, and
        # the one left without a free device says so (instead of reading someone else's).
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (
                transport.claimed_by(paths[0]) == "third" and c.connected.is_set()
                and transport.claimed_by(paths[1]) in ("first", "second")):
            time.sleep(0.05)
        assert c.connected.is_set() and transport.claimed_by(paths[0]) == "third"
        loser = b if transport.claimed_by(paths[1]) == "first" else a
        deadline = time.monotonic() + 3
        while "no free device" not in loser.status.detail and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not loser.connected.is_set() and "no free device" in loser.status.detail
        assert "in use: " in loser.status.detail  # says who has them
        # A fixed path someone else holds is refused outright.
        with pytest.raises(Exception, match="in use by third"):
            transport.open_transport(paths[0], owner="intruder")
        # Unassigning "third" frees its device, and the pattern left without one takes it.
        c.set_port("none")
        deadline = time.monotonic() + 3
        while not (loser.connected.is_set() and c.status.detail == "no port chosen") \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not c.connected.is_set() and c.status.detail == "no port chosen"
        assert loser.connected.is_set() and transport.claimed_by(paths[0]) == loser.name
    finally:
        gs.stop()
        for master, _, slave in ptys:
            os.close(master)
            os.close(slave)
    assert all(transport.claimed_by(p) is None for p in paths)  # released on close


def test_write_key_to_config_sets_or_adds(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("plugins:\n  - name: trk\n    type: tracker\n    port: X   # keep\n    el_max: 180\n"
                   "  - name: other\n    type: x\n    invert_el: false\n")
    assert P.write_key_to_config(cfg, "trk", "invert_el", True)  # added to trk, not other
    assert P.write_key_to_config(cfg, "trk", "port", "/dev/cu.a")
    assert P.write_key_to_config(cfg, "other", "invert_el", True)
    assert not P.write_key_to_config(cfg, "missing", "invert_el", True)
    assert cfg.read_text() == ("plugins:\n  - name: trk\n    type: tracker\n    port: /dev/cu.a   # keep\n"
                               "    el_max: 180\n    invert_el: true\n"
                               "  - name: other\n    type: x\n    invert_el: true\n")
