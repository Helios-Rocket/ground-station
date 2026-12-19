"""Stream panel: the livestream director console (a small vision mixer) plus OBS control.

* **Program / PiP** rows: one button per camera. Program is what fills the
  broadcast; PiP is the inset (or the right half in *split*). Picking a camera
  by hand turns the automatic director off; **AUTO** turns it back on.
* Layout, theme and units of the broadcast page; which overlay elements show.
* Lower-third messages ("Recovery team rolling").
* Optional live preview of the exact page OBS shows (QtWebEngine), and the OBS
  stream/record buttons with status.

Everything goes through the overlay plugin's commands, so the same controls
work from scripts (``api.send("overlay", "set_program", camera=...)``).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .options import Opt
from .panels import VEHICLE_COLORS, Panel

ELEMENT_LABELS = {"clock": "Clock", "timeline": "Timeline", "stages": "Stage data", "map": "Mini-map",
                  "attitude": "Attitude", "callouts": "Event callouts", "milestones": "Milestone callouts",
                  "countdown": "Final countdown",
                  "brand": "Branding", "live": "LIVE badge", "lower_third": "Lower third",
                  "ladder": "Altitude ladder", "explainers": "Explainers",
                  "captions": "Announcer captions", "poll": "Go/No-Go board"}
#: Tabs of the LOOK section and the settings on each (anything new lands on "Surface").
#: Theme picker entries. The first three are the originals; the rest are full designs.
THEME_LABELS = {
    "orbit": "Orbit (cinematic)", "hud": "HUD (data-rich)", "minimal": "Minimal",
    "flightdeck": "Flight deck (fighter HUD)", "documentary": "Documentary (editorial)",
    "apollo": "Apollo 1969 (split-flap, dials)", "aurora": "Aurora (data art)",
    "tower": "Timing tower (motorsport)", "onboard": "Onboard (motorsport)", "holo": "Holo (sci-fi)",
    "blueprint": "Blueprint (engineering drawing)", "newsroom": "Newsroom (cable news)",
    "jumbotron": "Jumbotron (stadium LED)", "viewfinder": "Viewfinder (camera, corners only)",
    "rails": "Rails (edges only)",
}
LOOK_TABS: dict[str, tuple[str, ...]] = {
    "Type": ("font", "readout", "gauge", "alt_gauge", "motion", "bounce"),
    "Surface": ("panels", "corners", "palette", "trim", "entrance", "arrange", "finish", "tint", "vignette"),
    "Cards": ("card_stages", "card_clock", "card_timeline", "card_ladder", "card_callout", "card_captions"),
    "Frame": ("camera", "trace", "plan", "side"),
    "Blocks": ("font_stages", "font_clock", "font_timeline", "font_ladder", "font_callout",
               "font_captions", "readout_stages", "readout_clock"),
}
#: Menu names for look keys whose key alone would be unclear.
LOOK_NAMES = {"plan": "Timeline plan", "alt_gauge": "Altitude gauge", "side": "Side display",
              **{f"font_{b}": f"{b.capitalize()} font" for b in
                 ("stages", "clock", "timeline", "ladder", "callout", "captions")},
              "readout_stages": "Stages numbers", "readout_clock": "Clock numbers"}
NUMBER_LABELS = {"opacity": "Opacity %", "blur": "Blur px", "refraction": "Refraction",
                 "dispersion": "Dispersion", "sheen": "Edge light", "pad": "Card padding %",
                 "odo_pad": "Odometer room %"}
DATA_LABELS = {"speed": "Speed", "altitude": "Altitude", "vspeed": "Vertical speed",
               "accel": "Acceleration (G)",
               "mach": "Mach", "q": "Dynamic pressure", "range": "Range from station",
               "downrange": "Downrange", "apogee": "Highest point", "none": "(nothing)"}
LOOK_TIPS = {
    "font": "Typeface of the stream graphics",
    "readout": "How numbers change: smooth, stepped (hardware refresh), rolling odometer, or LED segments",
    "gauge": "Progress arc, or a dial with ticks and a needle",
    "alt_gauge": "Altitude gauge like the others, or a barometric altimeter (hands for hundreds, "
                 "thousands and ten-thousands, the number in a counter window)",
    "side": "At the side: the altitude ladder, or an altimeter showing both stages (a hand and a "
            "counter each, in the stage colours)",
    "motion": "Smooth easing, or physical needles with mass and spring",
    "finish": "Surface: clean, film grain, CRT monitor, or hardware panels",
    "tint": "Full colour, or a monochrome phosphor (graphics only, not the cameras)",
    "vignette": "Darkening toward the corners of the picture",
    "bounce": "How much odometer drums and physical needles overshoot before they settle",
    "corners": "Corner shape of panels, badges and the picture-in-picture",
    "panels": "Panel material: solid, frosted glass, smoked (darkening filter), outline or none",
    "palette": "Colours of the panels and their text",
    "arrange": "Data floating over the picture, each block on its own card, or one scoreboard band",
    "entrance": "How callouts, the lower third and the poll come in",
    "trim": "Decoration on callouts and the poll",
    "camera": "Where the camera sits: whole screen, above a band holding the graphics (nothing covers "
              "the picture), or between letterbox bars",
    "trace": "Each stage's altitude over the flight, drawn faintly across the picture (any theme)",
    "card_stages": "Stage gauges on their own card (auto: when Arrange is widgets). "
                   "A material (glass, smoked…) gives this card its own, whatever Panels says",
    "card_clock": "Clock on its own card (auto: when Arrange is widgets); material: as for stages",
    "card_timeline": "Timeline on its own card (auto: same as the clock; when both are on they "
                     "share one card); material: as for stages",
    "card_ladder": "Altitude ladder on its own card (auto: when Arrange is widgets); "
                   "material: as for stages",
    "card_callout": "Callouts on a panel, or text straight on the picture (auto: on); "
                    "material: as for stages",
    "card_captions": "Captions on a panel, or text straight on the picture (auto: on); "
                     "material: as for stages",
    "plan": "Timeline: hidden = only events, as they happen; expected = also the flight plan's times "
            "(hollow); windows = the plan's t_min…t_max ranges as bands",
    "opacity": "How opaque panels and cards are",
    "blur": "How much glass blurs the picture behind it",
    "refraction": "Glass bends the picture behind it",
    "dispersion": "Colours split where the glass bends the light, like a prism",
    "sheen": "Light catching the edges of glass panels",
    "pad": "Padding inside cards and panels, % of the normal (more room round the contents)",
    "odo_pad": "Room round each odometer digit: 0 = tight drums; more shows a sliver of the "
               "digits above and below, like a real counter",
    **{f"font_{b}": f"Typeface of the {b} alone (auto: the Font setting)"
       for b in ("stages", "clock", "timeline", "ladder", "callout", "captions")},
    "readout_stages": "How the stage gauges' numbers change (auto: the Readout setting)",
    "readout_clock": "How the clock's digits change (auto: the Readout setting)",
}


def webengine_available() -> bool:
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        return False
    return True


class StreamPanel(Panel):
    title = "Stream"

    def __init__(self, api: Any):
        super().__init__(api)
        self.sub = api.subscribe("stream.*", "director.*", "announcer.*")
        self.obs = api.plugin_names("obs")
        overlays = api.plugin_names("overlay")
        self.overlay = overlays[0] if overlays else None
        self.url = api.overlay_url()
        self.director: dict[str, Any] = {}
        self._cams: list[str] = []
        self.preview: Any = None
        lay = QVBoxLayout(self)
        lay.setSpacing(8)

        # ---- OBS status + buttons
        self.status = QLabel("OBS: not configured" if not self.obs else "OBS: connecting…")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.buttons = QWidget()
        row = QHBoxLayout(self.buttons)
        row.setContentsMargins(0, 0, 0, 0)
        for label, cmd in (("Setup scene", "setup_scene"), ("Refresh overlay", "refresh_overlay"),
                           ("Start stream", "start_stream"),
                           ("Stop stream", "stop_stream"), ("Start record", "start_record"),
                           ("Stop record", "stop_record")):
            b = QPushButton(label)
            b.setEnabled(bool(self.obs))
            b.clicked.connect(lambda _=False, c=cmd: self._send_obs(c))
            row.addWidget(b)
        row.addStretch()
        lay.addWidget(self.buttons)
        self.buttons.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        # ---- director: program / pip rows
        self.director_box = QGroupBox("Broadcast director")
        dl = QGridLayout(self.director_box)
        dl.setHorizontalSpacing(8)
        self.auto = QPushButton("AUTO")
        self.auto.setCheckable(True)
        self.auto.setToolTip("Automatic director: cut cameras on flight events (liftoff, separation, ...)")
        self.auto.clicked.connect(lambda on: self._send("auto", on=on))
        self.swap = QPushButton("Swap ⇄")
        self.swap.setToolTip("Swap program and picture-in-picture")
        self.swap.clicked.connect(lambda: self._send("swap"))
        self.program_row = QHBoxLayout()
        self.pip_row = QHBoxLayout()
        self.program_group = QButtonGroup(self)
        self.pip_group = QButtonGroup(self)
        dl.addWidget(self._caption("PROGRAM"), 0, 0)
        dl.addLayout(self.program_row, 0, 1)
        dl.addWidget(self._caption("PIP"), 1, 0)
        dl.addLayout(self.pip_row, 1, 1)
        # layout / theme / units
        self.layout_box = QComboBox()
        for v, label in (("full", "Full screen"), ("pip", "Picture in picture"), ("split", "Split screen")):
            self.layout_box.addItem(label, v)
        self.layout_box.activated.connect(lambda _i: self._combo("set_layout", "layout", self.layout_box))
        self.theme_box = QComboBox()
        for v, label in THEME_LABELS.items():
            self.theme_box.addItem(label, v)
        self.theme_box.activated.connect(lambda _i: self._combo("set_theme", "theme", self.theme_box))
        self.units_box = QComboBox()
        for v, label in (("", "Units: as station"), ("imperial", "Imperial"), ("metric", "Metric")):
            self.units_box.addItem(label, v)
        self.units_box.activated.connect(lambda _i: self._combo("set_units", "units", self.units_box))
        sel = QHBoxLayout()
        for w in (self.auto, self.swap, self.layout_box, self.theme_box, self.units_box):
            sel.addWidget(w)
        sel.addStretch()
        dl.addLayout(sel, 2, 0, 1, 2)
        # elements
        self.elements = QWidget()
        eg = QGridLayout(self.elements)
        eg.setContentsMargins(0, 0, 0, 0)
        self.element_boxes: dict[str, QCheckBox] = {}
        for i, (key, label) in enumerate(ELEMENT_LABELS.items()):
            cb = QCheckBox(label)
            cb.setChecked(True)
            cb.clicked.connect(lambda on, k=key: self._send("show", element=k, on=on))
            self.element_boxes[key] = cb
            eg.addWidget(cb, i // 4, i % 4)
        dl.addWidget(self.elements, 3, 0, 1, 2)
        # lower third
        self.msg_text = QLineEdit()
        self.msg_text.setPlaceholderText("Lower third, e.g. Recovery team rolling")
        self.msg_sub = QLineEdit()
        self.msg_sub.setPlaceholderText("Second line (optional)")
        self.msg_secs = QDoubleSpinBox(minimum=0, maximum=3600, value=15, suffix=" s")
        self.msg_secs.setToolTip("How long to show it (0 = until cleared)")
        show = QPushButton("Show")
        show.clicked.connect(self._show_message)
        self.msg_text.returnPressed.connect(self._show_message)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self._send("clear_message"))
        ml = QHBoxLayout()
        ml.addWidget(self.msg_text, 3)
        ml.addWidget(self.msg_sub, 2)
        dl.addLayout(ml, 4, 0, 1, 2)
        ml2 = QHBoxLayout()
        for w in (self.msg_secs, show, clear):
            ml2.addWidget(w)
        ml2.addStretch()
        dl.addLayout(ml2, 5, 0, 1, 2)
        # instant replay
        self.replay_secs = QDoubleSpinBox(minimum=2, maximum=60, value=8, suffix=" s")
        self.replay_secs.setToolTip("How much of the past to replay")
        self.replay_speed = QComboBox()
        for v, label in ((0.25, "¼ speed"), (0.5, "½ speed"), (1.0, "Real time")):
            self.replay_speed.addItem(label, v)
        self.replay_speed.setCurrentIndex(1)
        self.replay_btn = QPushButton("⟲ Replay")
        self.replay_btn.setToolTip("Replay the last seconds of the program camera, in slow motion")
        self.replay_btn.clicked.connect(lambda: self._send(
            "replay", seconds=self.replay_secs.value(), speed=self.replay_speed.currentData()))
        self.replay_stop = QPushButton("End replay")
        self.replay_stop.clicked.connect(lambda: self._send("stop_replay"))
        rl = QHBoxLayout()
        rl.addWidget(self._caption("REPLAY"))
        for w in (self.replay_secs, self.replay_speed, self.replay_btn, self.replay_stop):
            rl.addWidget(w)
        rl.addStretch()
        dl.addLayout(rl, 6, 0, 1, 2)
        # announcer (only with an announcer plugin): say a line, mute the voice
        anns = api.plugin_names("announcer")
        self.announcer = anns[0] if anns else None
        self.say_text = QLineEdit()
        self.say_text.setPlaceholderText("Announcer: type a line to speak + caption")
        self.say_text.returnPressed.connect(self._say)
        say = QPushButton("Say")
        say.clicked.connect(self._say)
        self.mute = QCheckBox("Mute voice")
        self.mute.setToolTip("Captions keep showing on the stream")
        self.mute.toggled.connect(lambda on: self._send_to(self.announcer, "mute" if on else "unmute"))
        self.voice_box = QComboBox()
        self.voice_box.setToolTip("Announcer voice (installed voices; get more natural Premium voices in "
                                  "System Settings → Accessibility → Spoken Content)")
        self.voice_box.activated.connect(
            lambda _i: self._send_to(self.announcer, "set_voice", voice=self.voice_box.currentData() or ""))
        self.energy_box = QComboBox()
        for label, v in (("Calm", 0.3), ("Lively", 1.0), ("Hype!", 1.8)):
            self.energy_box.addItem(label, v)
        self.energy_box.setCurrentIndex(1)
        self.energy_box.setToolTip("How fired up the announcer sounds")
        self.energy_box.activated.connect(
            lambda _i: self._send_to(self.announcer, "set_excitement", value=self.energy_box.currentData()))
        test = QPushButton("Test")
        test.setToolTip("\"Stand by for liftoff!\" in the current voice")
        test.clicked.connect(lambda: self._send_to(self.announcer, "test"))
        self._voices_shown: list[Any] | None = None
        al = QHBoxLayout()
        al.addWidget(self._caption("VOICE"))
        al.addWidget(self.say_text, 1)
        for w in (say, self.voice_box, self.energy_box, test, self.mute):
            al.addWidget(w)
        self.announce_row = QWidget()
        self.announce_row.setLayout(al)
        al.setContentsMargins(0, 0, 0, 0)
        self.announce_row.setVisible(self.announcer is not None)
        dl.addWidget(self.announce_row, 7, 0, 1, 2)
        # look: a preset, then one combo per aspect (font, readout, gauge, ...). Filled from the
        # overlay's director state, so new options there show up here without a change.
        self.look_preset = QComboBox()
        self.look_preset.setToolTip("Ready-made looks for the stream graphics")
        self.look_preset.activated.connect(lambda _i: self._set_preset(self.look_preset.currentData()))
        self.look_boxes: dict[str, QComboBox] = {}
        self.look_sliders: dict[str, QSlider] = {}
        self.data_boxes: list[QComboBox] = []
        self.data_extra: dict[str, QCheckBox] = {}
        self.data_icon = QCheckBox("Rocket icon")
        self.data_icon.setChecked(True)
        self.data_icon.clicked.connect(lambda on: self._send("set_data", icon=on))
        look_box = QWidget()
        lv = QVBoxLayout(look_box)
        lv.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self._caption("LOOK"))
        top.addWidget(self.look_preset)
        top.addStretch()
        lv.addLayout(top)
        self.look_tabs = QTabWidget()
        self.look_tabs.setDocumentMode(True)
        self.look_grids: dict[str, QGridLayout] = {}
        for tab in (*LOOK_TABS, "Glass", "Data"):
            w = QWidget()
            self.look_grids[tab] = QGridLayout(w)
            self.look_grids[tab].setContentsMargins(4, 4, 4, 4)
            self.look_tabs.addTab(w, tab)
        lv.addWidget(self.look_tabs)
        dl.addWidget(look_box, 8, 0, 1, 2)
        # your own presets: save any combination of look / elements / theme+layout, load it later
        self.preset_box = QComboBox()
        self.preset_box.setMinimumWidth(160)
        self.preset_box.setToolTip("Your saved presets (what each holds is in brackets)")
        load = QPushButton("Load")
        load.clicked.connect(lambda: self.preset_box.currentData()
                             and self._send("load_preset", name=self.preset_box.currentData()))
        delete = QPushButton("Delete")
        delete.clicked.connect(self._delete_preset)
        self.preset_name = QLineEdit()
        self.preset_name.setPlaceholderText("Save current as… e.g. Launch day")
        self.preset_name.returnPressed.connect(self._save_preset)
        self.preset_parts: dict[str, QCheckBox] = {}
        for part, label in (("look", "Look"), ("elements", "Elements"), ("scene", "Theme/layout"),
                            ("data", "Gauge data")):
            cb = QCheckBox(label)
            cb.setChecked(True)
            cb.setToolTip(f"Include the {label.lower()} in the saved preset")
            self.preset_parts[part] = cb
        save = QPushButton("Save")
        save.clicked.connect(self._save_preset)
        pr = QHBoxLayout()
        pr.addWidget(self._caption("MY PRESETS"))
        for w in (self.preset_box, load, delete):
            pr.addWidget(w)
        pr.addStretch()
        dl.addLayout(pr, 9, 0, 1, 2)
        ps = QHBoxLayout()
        ps.addWidget(self.preset_name, 1)
        for w in (*self.preset_parts.values(), save):
            ps.addWidget(w)
        dl.addLayout(ps, 10, 0, 1, 2)
        self.last_cut = QLabel("")
        self.last_cut.setStyleSheet("color: gray")
        self.last_cut.setWordWrap(True)
        dl.addWidget(self.last_cut, 11, 0, 1, 2)
        dl.setColumnStretch(1, 1)
        self.director_box.setEnabled(self.overlay is not None)
        lay.addWidget(self.director_box)

        # ---- preview + URLs
        self.urls = QWidget()
        ul = QHBoxLayout(self.urls)
        ul.setContentsMargins(0, 0, 0, 0)
        if self.url:
            u = QLabel(f"Broadcast page: <a href='{self.url}'>{self.url}</a>"
                       "  (OBS browser source, 1920×1080)")
            u.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            u.setOpenExternalLinks(True)
            ul.addWidget(u)
            ob = QPushButton("Open in browser")
            ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.url)))
            ul.addWidget(ob)
        else:
            ul.addWidget(QLabel("No overlay plugin configured (type: overlay)."))
        ul.addStretch()
        self.preview_toggle = QCheckBox("Live preview")
        self.preview_toggle.setEnabled(bool(self.url) and webengine_available())
        self.preview_toggle.setToolTip("Show the broadcast page here (uses some CPU/GPU)"
                                       if webengine_available() else "QtWebEngine is not installed")
        self.preview_toggle.toggled.connect(lambda on: self.set_options({"preview": on}))
        ul.addWidget(self.preview_toggle)
        lay.addWidget(self.urls)
        self.preview_holder = QVBoxLayout()
        lay.addLayout(self.preview_holder, 1)
        self.msg = QLabel("")
        lay.addWidget(self.msg)
        self.apply_options()

    @staticmethod
    def _caption(text: str) -> QLabel:
        lab = QLabel(text)
        f = QFont()
        f.setBold(True)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        f.setPointSize(8)
        lab.setFont(f)
        return lab

    def options(self) -> list[Opt]:
        return [
            Opt("status_pt", "Status font size (pt)", 13, minimum=8, maximum=72),
            Opt("show_buttons", "Show OBS buttons", True),
            Opt("show_director", "Show the broadcast director", True),
            Opt("show_elements", "Show element toggles", True),
            Opt("show_urls", "Show page link", True),
            Opt("preview", "Live preview of the broadcast", False,
                tip="Embedded browser showing exactly what OBS shows"),
        ]

    def apply_options(self) -> None:
        f = QFont()
        f.setPointSize(self.opts["status_pt"])
        f.setBold(True)
        self.status.setFont(f)
        self.buttons.setVisible(self.opts["show_buttons"])
        self.director_box.setVisible(self.opts["show_director"])
        self.elements.setVisible(self.opts["show_elements"])
        self.urls.setVisible(self.opts["show_urls"])
        want = bool(self.opts["preview"] and self.url and webengine_available())
        if self.preview_toggle.isChecked() != want:
            self.preview_toggle.blockSignals(True)
            self.preview_toggle.setChecked(want)
            self.preview_toggle.blockSignals(False)
        if want and self.preview is None:
            from PySide6.QtWebEngineWidgets import QWebEngineView

            self.preview = QWebEngineView()
            self.preview.page().setAudioMuted(True)  # the voice belongs to OBS, not a second copy here
            self.preview.setMinimumHeight(180)
            self.preview.load(QUrl(self.url))
            self.preview_holder.addWidget(self.preview)
        elif not want and self.preview is not None:
            self.preview.setParent(None)
            self.preview.page().deleteLater()
            self.preview.deleteLater()
            self.preview = None

    # ------------------------------------------------------------- commands
    def _send(self, cmd: str, **kw: Any) -> None:
        if not self.overlay:
            return
        try:
            self.api.send(self.overlay, cmd, **kw)
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"error: {e}")

    def _combo(self, cmd: str, key: str, box: QComboBox) -> None:
        self._send(cmd, **{key: box.currentData()})

    def _send_obs(self, cmd: str) -> None:
        try:
            self.api.send(self.obs[0], cmd)
            self.msg.setText(f"sent {cmd}")
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"error: {e}")

    def _send_to(self, plugin: str | None, cmd: str, **kw: Any) -> None:
        if not plugin:
            return
        try:
            self.api.send(plugin, cmd, **kw)
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"error: {e}")

    def _apply_announcer(self, a: dict[str, Any]) -> None:
        """Voice list (once) and the current voice / excitement from ``announcer.<name>``."""
        voices = a.get("voices") or []
        if voices != self._voices_shown:
            self._voices_shown = voices
            self.voice_box.clear()
            self.voice_box.addItem("Default voice", "")
            # Locale order: Australian first, then the other English voices, then the rest.
            def key(v: list[str]) -> tuple[int, str, str]:
                loc = v[1]
                return (0 if loc == "en_AU" else 1 if loc.startswith("en") else 2, loc, v[0])
            for name, loc in sorted(voices, key=key):
                self.voice_box.addItem(f"{name}  ·  {loc}", name)
        i = self.voice_box.findData(a.get("voice") or "")
        if i >= 0 and i != self.voice_box.currentIndex():
            self.voice_box.setCurrentIndex(i)
        self.voice_box.setEnabled(bool(a.get("voiced")))
        ex = a.get("excitement")
        if isinstance(ex, (int, float)):
            j = min(range(self.energy_box.count()), key=lambda k: abs(self.energy_box.itemData(k) - ex))
            if j != self.energy_box.currentIndex():
                self.energy_box.setCurrentIndex(j)

    def _say(self) -> None:
        text = self.say_text.text().strip()
        if text:
            self._send_to(self.announcer, "say", text=text)
            self.say_text.clear()

    def _show_message(self) -> None:
        text = self.msg_text.text().strip()
        if text:
            self._send("message", text=text, sub=self.msg_sub.text().strip(), seconds=self.msg_secs.value())

    # --------------------------------------------------------------- update
    def _rebuild_cameras(self, cams: list[dict[str, Any]]) -> None:
        names = [c["name"] for c in cams]
        if names == self._cams:
            return
        self._cams = names
        for group, row in ((self.program_group, self.program_row), (self.pip_group, self.pip_row)):
            for b in group.buttons():
                group.removeButton(b)
                b.setParent(None)
                b.deleteLater()
            while row.count():
                item = row.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
        for c in cams:
            col = VEHICLE_COLORS.get(c.get("vehicle") or "", "#9aa5b1")
            for group, row, cmd in ((self.program_group, self.program_row, "set_program"),
                                    (self.pip_group, self.pip_row, "set_pip")):
                b = QPushButton(c.get("label") or c["name"])
                b.setCheckable(True)
                b.setProperty("camera", c["name"])
                b.setToolTip(f"{c['name']} ({c.get('vehicle') or 'no stage'})")
                b.setStyleSheet(f"QPushButton {{ border-left: 4px solid {col}; }}")
                b.clicked.connect(lambda _=False, n=c["name"], cmd=cmd: self._send(cmd, camera=n))
                group.addButton(b)
                row.addWidget(b)
        none = QPushButton("None")
        none.setCheckable(True)
        none.setProperty("camera", "")
        none.clicked.connect(lambda: self._send("set_pip", camera=""))
        self.pip_group.addButton(none)
        self.pip_row.addWidget(none)
        self.program_row.addStretch()
        self.pip_row.addStretch()

    def _apply_director(self, d: dict[str, Any]) -> None:
        self.director = d
        self._rebuild_cameras(d.get("cameras") or [])
        t = theme.current()
        for b in self.program_group.buttons():
            on = b.property("camera") == d.get("program")
            b.setChecked(on)
            col = VEHICLE_COLORS.get(next((c.get("vehicle") for c in d.get("cameras") or []
                                           if c["name"] == b.property("camera")), "") or "", "#9aa5b1")
            live = f"QPushButton:checked {{ background: {t.bad}; color: white; border-color: {t.bad}; }}"
            b.setStyleSheet(f"QPushButton {{ border-left: 4px solid {col}; }}" + (live if on else ""))
        for b in self.pip_group.buttons():
            b.setChecked((b.property("camera") or None) == d.get("pip"))
        self.auto.setChecked(bool(d.get("auto")))
        self.auto.setStyleSheet(f"QPushButton:checked {{ background: {t.ok}; color: white; }}")
        for box, key in ((self.layout_box, "layout"), (self.theme_box, "theme"), (self.units_box, "units")):
            i = box.findData(d.get(key) or "")
            if i >= 0 and i != box.currentIndex():
                box.setCurrentIndex(i)
        for k, cb in self.element_boxes.items():
            cb.setChecked(bool((d.get("show") or {}).get(k, True)))
        self._apply_look(d)
        self._apply_presets(d.get("presets") or {})
        cut = d.get("last_cut")
        msg = d.get("message")
        bits = []
        if cut:
            bits.append(f"last cut: {cut.get('why', '')}")
        if msg and msg.get("text"):
            bits.append(f"on air: “{msg['text']}”")
        rp = d.get("replay")
        if rp:
            bits.append(f"REPLAY on air: {rp.get('camera')} ({rp.get('label') or 'manual'})")
        self.replay_stop.setEnabled(bool(rp))
        self.last_cut.setText("   ·   ".join(bits))

    def _save_preset(self) -> None:
        name = self.preset_name.text().strip()
        parts = [p for p, cb in self.preset_parts.items() if cb.isChecked()]
        if not name or not parts:
            self.msg.setText("name the preset and tick at least one part to save")
            return
        self._send("save_preset", name=name, parts=parts)
        self.preset_name.clear()
        self.msg.setText(f"saved preset “{name}” ({', '.join(parts)})")

    def _delete_preset(self) -> None:
        name = self.preset_box.currentData()
        if name:
            self._send("delete_preset", name=name)
            self.msg.setText(f"deleted preset “{name}”")

    def _apply_presets(self, presets: dict[str, list[str]]) -> None:
        items = [(f"{n}  [{', '.join(parts)}]", n) for n, parts in presets.items()]
        box = self.preset_box
        have = [(box.itemText(i), box.itemData(i)) for i in range(box.count())]
        if items != have:
            cur = self.preset_box.currentData()
            self.preset_box.clear()
            for label, n in items:
                self.preset_box.addItem(label, n)
            i = self.preset_box.findData(cur)
            if i >= 0:
                self.preset_box.setCurrentIndex(i)

    def _set_preset(self, name: str | None) -> None:
        if name:  # "Custom" is just the label for a hand-made combination
            self._send("set_look", preset=name)

    def _apply_look(self, d: dict[str, Any]) -> None:
        """Build the look controls once (from the overlay's lists), then keep them in step."""
        looks, look = d.get("looks") or {}, d.get("look") or {}
        presets = d.get("look_presets") or {}
        numbers = d.get("look_numbers") or {}
        if looks and not self.look_boxes:
            self._build_look(looks, presets, numbers, d.get("data_qtys") or [])
        for key, box in self.look_boxes.items():
            i = box.findData(look.get(key))
            if i >= 0 and i != box.currentIndex():
                box.setCurrentIndex(i)
        for key, sl in self.look_sliders.items():
            if not sl.isSliderDown() and look.get(key) is not None and sl.value() != round(look[key]):
                sl.blockSignals(True)
                sl.setValue(round(look[key]))
                sl.blockSignals(False)
                sl.property("label").setText(str(round(look[key])))
        data = d.get("data") or {}
        for i, box in enumerate(self.data_boxes):
            j = box.findData((data.get("gauges") or ["", ""])[i])
            if j >= 0 and j != box.currentIndex():
                box.setCurrentIndex(j)
        for k, cb in self.data_extra.items():
            cb.setChecked(k in (data.get("extra") or []))
        self.data_icon.setChecked(data.get("icon", True) is not False)
        # which preset is on air: the one whose full look matches (else Custom)
        base = {k: v[0] for k, v in looks.items()} | {k: v[2] for k, v in numbers.items()}
        full = {name: base | p for name, p in presets.items()}
        name = next((n for n, p in full.items() if p == look), "")
        i = self.look_preset.findData(name)
        if i >= 0 and i != self.look_preset.currentIndex():
            self.look_preset.setCurrentIndex(i)

    def _build_look(self, looks: dict[str, list[str]], presets: dict[str, Any],
                    numbers: dict[str, list[float]], qtys: list[str]) -> None:
        self.look_preset.addItem("Custom", "")
        for name in presets:
            self.look_preset.addItem(name.replace("_", " ").capitalize(), name)
        placed: dict[str, int] = {}
        for key, vals in looks.items():
            tab = next((t for t, keys in LOOK_TABS.items() if key in keys), "Surface")
            box = QComboBox()
            box.setToolTip(LOOK_TIPS.get(key, key))
            label = LOOK_NAMES.get(key) or key.removeprefix("card_").replace("_", " ").capitalize()
            for v in vals:
                box.addItem(f"{label}: {v.replace('_', ' ')}", v)
            box.activated.connect(
                lambda _i, k=key, b=box: self._send("set_look", key=k, value=b.currentData()))
            self.look_boxes[key] = box
            n = placed.get(tab, 0)
            placed[tab] = n + 1
            self.look_grids[tab].addWidget(box, n // 3, n % 3)
        grid = self.look_grids["Glass"]
        for row, (key, (lo, hi, default)) in enumerate(numbers.items()):
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(int(lo), int(hi))
            sl.setValue(int(default))
            sl.setToolTip(LOOK_TIPS.get(key, key))
            val = QLabel(str(int(default)))
            val.setMinimumWidth(28)
            sl.setProperty("label", val)
            sl.valueChanged.connect(lambda v, k=key, lab=val: (lab.setText(str(v)),
                                                                self._send("set_look", key=k, value=v)))
            self.look_sliders[key] = sl
            grid.addWidget(QLabel(NUMBER_LABELS.get(key, key)), row, 0)
            grid.addWidget(sl, row, 1)
            grid.addWidget(val, row, 2)
        grid = self.look_grids["Data"]
        for i in range(2):
            box = QComboBox()
            box.setToolTip(f"What gauge {i + 1} of each stage shows")
            for q in qtys:
                box.addItem(f"Gauge {i + 1}: {DATA_LABELS.get(q, q)}", q)
            box.activated.connect(lambda _i: self._send(
                "set_data", gauges=[b.currentData() for b in self.data_boxes]))
            self.data_boxes.append(box)
            grid.addWidget(box, 0, i)
        grid.addWidget(self.data_icon, 0, 2)
        grid.addWidget(QLabel("Under the gauges:"), 1, 0)
        for n, q in enumerate(q for q in qtys if q != "none"):
            cb = QCheckBox(DATA_LABELS.get(q, q))
            cb.clicked.connect(lambda _on: self._send(
                "set_data", extra=[k for k, c in self.data_extra.items() if c.isChecked()]))
            self.data_extra[q] = cb
            grid.addWidget(cb, 2 + n // 3, n % 3)

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        if not msgs:
            return
        latest: dict[str, Any] = {}
        for m in msgs:
            latest[m.topic.partition(".")[0]] = m.data
        if "director" in latest:
            self._apply_director(latest["director"])
        if isinstance(latest.get("announcer"), dict):
            self._apply_announcer(latest["announcer"])
        s = latest.get("stream")
        if s is None:
            return
        if not s.get("connected"):
            self.status.setText("OBS: not connected")
            return
        live = "● LIVE " + s.get("stream_timecode", "") if s.get("streaming") else "not streaming"
        rec = "⏺ REC " + s.get("record_timecode", "") if s.get("recording") else "not recording"
        text = f"OBS: {live}   |   {rec}"
        if s.get("overlay_ok") is False:
            text += ("\n⚠ OBS shows a blank overlay: its built-in browser is not loading pages. "
                     "Restart OBS, then press Setup scene.")
        self.status.setText(text)
        self.status.setStyleSheet("color:#ef5350" if s.get("overlay_ok") is False else "")
