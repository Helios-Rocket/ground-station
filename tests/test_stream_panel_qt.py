"""Stream panel: the broadcast director console drives the overlay plugin."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")
pytest.importorskip("PySide6")

from tests.test_ui_qt import panel, pump, window  # noqa: E402, F401


def test_director_console(qtbot, window):  # noqa: F811
    win, gs = window
    sp = panel(win, "Stream")
    win.show_panel(sp)
    ov = gs.plugin("overlay")
    assert ov.wait_ready()
    assert sp.overlay == "overlay" and sp.url and ":0/" not in sp.url
    video = {p.name for p in gs.plugins.values() if p.type_name == "video"}
    cams = video | {"scene:map", "scene:3d"}  # virtual cameras (overlay option scenes)
    qtbot.waitUntil(lambda: len(sp.program_group.buttons()) == len(cams), timeout=5000)
    assert len(sp.pip_group.buttons()) == len(cams) + 1  # every camera + None
    names = [b.property("camera") for b in sp.program_group.buttons()]
    assert set(names) == cams and {"sustainer_eos_cam1", "booster_cam"} <= video

    # Program cut by hand: the director follows and AUTO turns off.
    target = next(b for b in sp.program_group.buttons() if b.property("camera") == "booster_cam")
    target.click()
    qtbot.waitUntil(lambda: ov.director_state()["program"] == "booster_cam", timeout=3000)
    qtbot.waitUntil(lambda: target.isChecked() and not sp.auto.isChecked(), timeout=3000)
    sp.auto.click()
    qtbot.waitUntil(lambda: ov.director_state()["auto"] is True, timeout=3000)

    none = next(b for b in sp.pip_group.buttons() if b.property("camera") == "")
    none.click()
    qtbot.waitUntil(lambda: ov.director_state()["pip"] != "booster_cam", timeout=3000)

    for box, value, key in ((sp.layout_box, "split", "layout"), (sp.theme_box, "hud", "theme"),
                            (sp.units_box, "metric", "units")):
        box.setCurrentIndex(box.findData(value))
        box.activated.emit(box.currentIndex())
        qtbot.waitUntil(lambda key=key, value=value: ov.director_state()[key] == value, timeout=3000)

    sp.element_boxes["map"].click()
    qtbot.waitUntil(lambda: ov.director_state()["show"]["map"] is False, timeout=3000)

    sp.msg_text.setText("Recovery team rolling")
    sp.msg_sub.setText("Booster on main")
    sp._show_message()
    qtbot.waitUntil(lambda: (ov.director_state()["message"] or {}).get("text") == "Recovery team rolling",
                    timeout=3000)
    qtbot.waitUntil(lambda: "Recovery team rolling" in sp.last_cut.text(), timeout=4000)
    sp.grab()


def test_preview_toggle(qtbot, window):  # noqa: F811
    from helios_gs.ui.qt.panel_stream import webengine_available

    win, gs = window
    sp = panel(win, "Stream")
    if not webengine_available():
        pytest.skip("no QtWebEngine")
    assert gs.plugin("overlay").wait_ready()
    sp.url = gs.plugin("overlay").url + "/"
    sp.set_options({"preview": True})
    assert sp.preview is not None and sp.preview_toggle.isChecked()
    pump(qtbot, 0.5)
    sp.set_options({"preview": False})
    assert sp.preview is None
    pump(qtbot, 0.1)


def test_stream_panel_without_overlay(qtbot, make_station, tmp_path):
    from helios_gs.ui.api import StationAPI
    from helios_gs.ui.qt.panel_stream import StreamPanel

    gs = make_station([])
    gs.start()
    sp = StreamPanel(StationAPI(gs))
    qtbot.addWidget(sp)
    assert sp.overlay is None and not sp.director_box.isEnabled()
    sp._send("set_theme", theme="hud")  # no-op, no crash
    sp.tick(True)
    sp.grab()


def test_announcer_row_says_and_mutes(qtbot, window):  # noqa: F811
    win, gs = window
    sp = panel(win, "Stream")
    ann = gs.plugin("announcer")
    assert sp.announcer == "announcer" and not sp.announce_row.isHidden()
    sp.say_text.setText("Recovery team rolling.")
    sp.say_text.returnPressed.emit()
    qtbot.waitUntil(lambda: "Recovery team rolling." in ann.spoken, timeout=3000)
    assert sp.say_text.text() == ""
    sp.mute.setChecked(True)
    qtbot.waitUntil(lambda: ann.muted, timeout=3000)


def test_voice_picker_and_energy(qtbot, window):  # noqa: F811
    win, gs = window
    sp = panel(win, "Stream")
    ann = gs.plugin("announcer")
    ann.voices = [("Samantha", "en_US"), ("Karen", "en_AU"), ("Thomas", "fr_FR"), ("Lee", "en_AU")]
    ann.voiced = True
    gs.send_command("announcer", "voices")  # republish the list
    qtbot.waitUntil(lambda: (sp.tick(True), sp.voice_box.count())[1] == 5, timeout=3000)
    labels = [sp.voice_box.itemText(i) for i in range(sp.voice_box.count())]
    assert labels[0] == "Default voice" and labels[1:3] == ["Karen  ·  en_AU", "Lee  ·  en_AU"]
    assert labels[-1].startswith("Thomas")  # other languages last
    sp.voice_box.setCurrentIndex(2)
    sp.voice_box.activated.emit(2)
    qtbot.waitUntil(lambda: ann.voice == "Lee", timeout=3000)
    sp.energy_box.setCurrentIndex(2)
    sp.energy_box.activated.emit(2)
    qtbot.waitUntil(lambda: ann.excitement == 1.8, timeout=3000)
    qtbot.waitUntil(lambda: (sp.tick(True), sp.voice_box.currentData())[1] == "Lee", timeout=3000)


def test_look_controls(qtbot, window):  # noqa: F811
    win, gs = window
    sp = panel(win, "Stream")
    win.show_panel(sp)
    ov = gs.plugin("overlay")
    assert ov.wait_ready()
    from helios_gs.sinks.overlay import LOOKS

    keys = set(LOOKS)
    qtbot.waitUntil(lambda: set(sp.look_boxes) == keys, timeout=5000)
    sp.look_preset.setCurrentIndex(sp.look_preset.findData("mission_control"))
    sp.look_preset.activated.emit(sp.look_preset.currentIndex())
    qtbot.waitUntil(lambda: ov.director_state()["look"]["finish"] == "hardware", timeout=3000)
    qtbot.waitUntil(lambda: sp.look_boxes["gauge"].currentData() == "dial", timeout=3000)
    box = sp.look_boxes["font"]
    box.setCurrentIndex(box.findData("typewriter"))
    box.activated.emit(box.currentIndex())
    qtbot.waitUntil(lambda: ov.director_state()["look"]["font"] == "typewriter", timeout=3000)
    qtbot.waitUntil(lambda: sp.look_preset.currentData() == "", timeout=3000)  # now "Custom"
    sl = sp.look_sliders["blur"]
    sl.setValue(7)
    qtbot.waitUntil(lambda: ov.director_state()["look"]["blur"] == 7, timeout=3000)
    sp.data_boxes[0].setCurrentIndex(sp.data_boxes[0].findData("mach"))
    sp.data_boxes[0].activated.emit(sp.data_boxes[0].currentIndex())
    qtbot.waitUntil(lambda: ov.director_state()["data"]["gauges"][0] == "mach", timeout=3000)
    sp.data_extra["apogee"].click()
    qtbot.waitUntil(lambda: "apogee" in ov.director_state()["data"]["extra"], timeout=3000)


def test_my_presets_row(qtbot, window):  # noqa: F811
    win, gs = window
    sp = panel(win, "Stream")
    win.show_panel(sp)
    ov = gs.plugin("overlay")
    assert ov.wait_ready()
    gs.send_command("overlay", "set_look", key="font", value="poster")
    sp.preset_name.setText("Sports night")
    sp.preset_parts["elements"].setChecked(False)
    sp._save_preset()
    qtbot.waitUntil(lambda: sp.preset_box.findData("Sports night") >= 0, timeout=3000)
    assert "look, scene" in sp.preset_box.itemText(sp.preset_box.findData("Sports night"))
    gs.send_command("overlay", "set_look", key="font", value="clean")
    qtbot.waitUntil(lambda: ov.director_state()["look"]["font"] == "clean", timeout=3000)
    sp.preset_box.setCurrentIndex(sp.preset_box.findData("Sports night"))
    sp._send("load_preset", name=sp.preset_box.currentData())
    qtbot.waitUntil(lambda: ov.director_state()["look"]["font"] == "poster", timeout=3000)
    sp._delete_preset()
    qtbot.waitUntil(lambda: sp.preset_box.findData("Sports night") < 0, timeout=3000)


def test_theme_picker_lists_every_theme():
    from helios_gs.sinks.overlay import THEMES
    from helios_gs.ui.qt.panel_stream import THEME_LABELS

    assert tuple(THEME_LABELS) == THEMES
