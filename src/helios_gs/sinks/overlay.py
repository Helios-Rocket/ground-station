"""Livestream overlay server: a SpaceX-style broadcast page for OBS, plus live data and video.

Endpoints (default ``http://127.0.0.1:8765``):

==============================  ================================================
``/``                           The broadcast page for an OBS *Browser Source*
                                (1920x1080): full-screen program camera with
                                overlays. Query: ``theme=``, ``layout=``,
                                ``units=``, ``program=``, ``pip=``, ``lock=1``
                                (ignore the director, use the query only).
``/static/<file>``              Page assets (``overlay_web/``; override any file
                                with the ``web_dir`` option to customise).
``/ws``                         WebSocket pushing the latest-state JSON.
``/api/state``                  Same JSON, one-shot (debugging / scripts).
``/api/director``               Director state (program/PiP camera, theme...).
``/video/<name>.mjpg`` / .jpg   MJPEG stream / latest frame of a video plugin.
``/tiles/<z>/<x>/<y>``          Offline map tiles (mini-map), from ``maps_dir``.
``/brand/logo``                 ``station.logo`` (branding).
==============================  ================================================

**Director.** One browser source shows the whole broadcast; the ground station
operator (Stream panel) or the automatic director chooses what it shows:
program camera, picture-in-picture, layout (``full``/``pip``/``split``),
theme, which elements are visible, and lower-third messages. Commands
(``cmd.<name>``): ``set_program`` (camera), ``set_pip`` (camera or empty),
``set_layout``, ``set_theme``, ``set_units``, ``show`` (element, on),
``message`` (text, sub, seconds), ``clear_message``, ``auto`` (on).
Choosing a camera by hand turns the automatic director off.

**Automatic director.** ``director_rules`` map flight events to cameras:
``@sustainer`` / ``@booster`` mean "the first camera on that stage". The
defaults follow the flight: booster camera at liftoff, sustainer after
separation, the booster camera for a few seconds when its main opens.

The ground station owns the cameras (most OSes allow one opener per camera);
OBS pulls everything from here, so recording and streaming share one capture.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import cv2
from aiohttp import web
from pydantic import BaseModel, Field

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin
from .recorders import _json_default

WEB_DIR = Path(__file__).with_name("overlay_web")
#: orbit/hud/minimal are the originals; the rest are complete designs (overlay_designs*.js).
THEMES = ("orbit", "hud", "minimal", "flightdeck", "documentary", "apollo", "aurora", "tower", "onboard",
          "holo", "blueprint", "newsroom", "jumbotron", "viewfinder", "rails")
LAYOUTS = ("full", "pip", "split")
ELEMENTS = ("clock", "timeline", "stages", "map", "attitude", "callouts", "countdown", "brand",
            "live", "lower_third", "ladder", "explainers", "captions", "poll", "milestones")
#: The "look" of the graphics, independent of theme and layout. First value = default
#: (the original look). See overlay_look.js.
#: A block's card: auto / on / off, or on with its own material.
CARD_VALUES = ("auto", "on", "off", "solid", "glass", "smoked", "outline")
#: Typeface (bundled in overlay_web/fonts, so it works offline). ``gothic`` is Century Gothic
#: when the computer has it (it comes with Microsoft Office), else the bundled look-alike Jost.
FONTS = ("clean", "broadcast", "mission", "techno", "stencil", "typewriter", "terminal",
         "gothic", "geometric", "din", "space", "orbitron", "poster", "rajdhani", "grotesk", "exo")
#: How numbers change: eased, hardware refresh (a few times a second), rolling odometer
#: drums, or seven-segment LED digits.
READOUTS = ("smooth", "stepped", "odometer", "segment")
LOOKS: dict[str, tuple[str, ...]] = {
    "font": FONTS,
    "readout": READOUTS,
    #: Gauge face: progress arc, or a dial with ticks and a needle.
    "gauge": ("arc", "dial"),
    #: The altitude gauge like the others, or a barometric altimeter (three hands, 0-9 dial).
    "alt_gauge": ("gauge", "altimeter"),
    #: At the side: the altitude ladder, or an altimeter with both stages' hands.
    "side": ("ladder", "altimeter"),
    #: Smooth easing, or physical: needles with mass and spring (overshoot, settle, jitter).
    "motion": ("smooth", "physical"),
    #: Surface: clean, film grain, CRT monitor, or hardware panels (bezels, screws, glass).
    "finish": ("clean", "grain", "crt", "hardware"),
    #: Colour, or a monochrome phosphor.
    "tint": ("color", "green", "amber"),
    #: Darkening toward the corners of the picture.
    "vignette": ("normal", "none", "light", "heavy", "extreme"),
    #: Overshoot of odometer drums and physical needles.
    "bounce": ("medium", "none", "low", "high"),
    # ---- style
    #: Corner shape of panels, badges and the PiP.
    "corners": ("square", "soft", "round", "pill", "cut"),
    #: Panel material: solid, frosted glass, smoked (a darkening filter), outline only, or none.
    "panels": ("solid", "glass", "smoked", "outline", "none"),
    #: Colours of panels and their text (stage colours stay the stage colours).
    "palette": ("graphite", "midnight", "seventies", "swiss", "paper", "neon", "deep_blue"),
    #: Data floating over the picture, each block on its own card, or one band across the bottom.
    "arrange": ("floating", "widgets", "scorebar"),
    #: How callouts, the lower third and the poll come in.
    "entrance": ("slide", "wipe", "pop", "fade"),
    #: Decoration of callouts and the poll.
    "trim": ("bar", "top", "brackets", "stripes", "none"),
    #: Where the camera sits: the whole screen, above a band the graphics live in (nothing
    #: covers the picture), or between letterbox bars.
    "camera": ("full", "band", "letterbox"),
    #: Each stage's altitude over time, drawn faintly behind the graphics (any theme).
    "trace": ("off", "faint", "glow", "grid"),
    #: Which blocks sit on their own card ("widget"): auto follows ``arrange``.
    #: Livestream timeline: only events as they happen; plus the flight plan's expected times
    #: (hollow markers); or the plan's windows (``t_min``..``t_max``) as bands.
    "plan": ("hidden", "expected", "windows"),
    #: Each block on its own card ("widget") or not, and of which material: auto follows
    #: ``arrange`` (the timeline follows the clock; callouts and captions default to a card),
    #: on uses the ``panels`` material, a material name overrides it for that block alone.
    "card_stages": CARD_VALUES,
    "card_clock": CARD_VALUES,
    "card_timeline": CARD_VALUES,
    "card_ladder": CARD_VALUES,
    "card_callout": CARD_VALUES,
    "card_captions": CARD_VALUES,
    #: A block's own typeface (auto: ``font``) ...
    "font_stages": ("auto", *FONTS),
    "font_clock": ("auto", *FONTS),
    "font_timeline": ("auto", *FONTS),
    "font_ladder": ("auto", *FONTS),
    "font_callout": ("auto", *FONTS),
    "font_captions": ("auto", *FONTS),
    #: ... and number style (auto: ``readout``).
    "readout_stages": ("auto", *READOUTS),
    "readout_clock": ("auto", *READOUTS),
}
#: Numeric look settings: (min, max, default). Panel opacity in %, blur in px, the glass
#: effects (refraction: the picture bends behind the panel; dispersion: colours split at the
#: bends, like a prism; sheen: light on the panel edges) in %.
LOOK_NUMBERS: dict[str, tuple[float, float, float]] = {
    "opacity": (0, 100, 82),
    "blur": (0, 40, 18),
    "refraction": (0, 100, 0),
    "dispersion": (0, 100, 0),
    "sheen": (0, 100, 35),
    #: Padding of cards and panels, % of the normal.
    "pad": (0, 250, 100),
    #: Room round each odometer digit (0 = tight drums; more shows a sliver of the neighbours).
    "odo_pad": (0, 100, 0),
}
#: What a stage's gauges and the line under them can show.
DATA_QTYS = ("speed", "altitude", "vspeed", "accel", "mach", "q", "range", "downrange", "apogee", "none")
DEFAULT_DATA: dict[str, Any] = {"gauges": ["speed", "altitude"], "extra": ["mach", "vspeed", "accel"],
                                "icon": True}
#: Ready-made combinations of LOOKS (set_look preset=...). Keys left out keep their default.
LOOK_PRESETS: dict[str, dict[str, str]] = {
    "original": {},
    "mission_control": {"font": "mission", "readout": "segment", "gauge": "dial", "motion": "physical",
                        "finish": "hardware"},
    "sports_tv": {"font": "broadcast", "readout": "odometer", "motion": "physical", "finish": "grain"},
    "retro_crt": {"font": "terminal", "readout": "stepped", "gauge": "dial", "motion": "physical",
                  "finish": "crt", "tint": "green"},
    "field_kit": {"font": "stencil", "readout": "segment", "gauge": "dial", "motion": "physical",
                  "finish": "hardware", "tint": "amber"},
    "techno": {"font": "techno", "readout": "stepped", "motion": "physical", "finish": "grain"},
    "glass": {"font": "gothic", "panels": "glass", "corners": "round", "arrange": "widgets",
              "entrance": "pop", "trim": "none", "vignette": "light", "motion": "physical", "bounce": "low",
              "opacity": 26, "blur": 20, "refraction": 25, "dispersion": 30, "sheen": 55},
    "swiss": {"font": "din", "palette": "swiss", "arrange": "widgets", "entrance": "wipe",
              "readout": "stepped", "vignette": "none", "opacity": 96},
    "seventies": {"font": "geometric", "palette": "seventies", "corners": "soft", "finish": "grain",
                  "vignette": "heavy", "entrance": "fade", "trim": "top", "gauge": "dial",
                  "motion": "physical"},
    "neon": {"font": "orbitron", "palette": "neon", "panels": "glass", "corners": "cut",
             "entrance": "pop", "trim": "brackets", "arrange": "widgets", "vignette": "heavy",
             "opacity": 38, "blur": 14, "refraction": 40, "dispersion": 70, "sheen": 60},
    "scoreboard": {"font": "poster", "readout": "odometer", "arrange": "scorebar", "palette": "deep_blue",
                   "opacity": 92,
                   "entrance": "wipe", "trim": "stripes", "motion": "physical"},
    "field_notes": {"font": "typewriter", "palette": "paper", "corners": "soft", "arrange": "widgets",
                    "opacity": 94,
                    "finish": "grain", "entrance": "fade", "trim": "brackets", "readout": "stepped"},
    "telemetry": {"font": "space", "corners": "cut", "panels": "smoked", "palette": "midnight", "opacity": 45,
                  "trim": "brackets", "readout": "stepped", "entrance": "wipe", "arrange": "widgets",
                  "gauge": "dial", "motion": "physical"},
    # The picture stays clear: graphics in a band under the camera, the flight traced faintly.
    "clear_view": {"camera": "band", "trace": "grid", "panels": "none", "vignette": "none"},
    "cinema": {"camera": "letterbox", "trace": "glow", "font": "geometric", "panels": "none",
               "vignette": "light"},
}


def _initial_look(cfg: dict[str, str]) -> dict[str, str]:
    """The configured look: a preset (if named) with explicit keys on top; bad values → default."""
    want = LOOK_PRESETS.get(cfg.get("preset", ""), {}) | cfg
    look: dict[str, Any] = {k: (want.get(k) if want.get(k) in vals else vals[0]) for k, vals in LOOKS.items()}
    for k, (lo, hi, default) in LOOK_NUMBERS.items():
        try:
            look[k] = min(hi, max(lo, float(want[k])))
        except (KeyError, TypeError, ValueError):
            look[k] = default
    return look


def default_look() -> dict[str, Any]:
    return _initial_look({})


def _check_look(changes: dict[str, Any]) -> dict[str, Any]:
    """Validated look changes (numbers clamped to their range); ValueError on a bad key or value."""
    out: dict[str, Any] = {}
    for k, v in changes.items():
        if k in LOOK_NUMBERS:
            lo, hi, _ = LOOK_NUMBERS[k]
            try:
                out[k] = min(hi, max(lo, float(v)))
            except (TypeError, ValueError):
                raise ValueError(f"look {k!r} must be a number") from None
        elif k in LOOKS and v in LOOKS[k]:
            out[k] = v
        else:
            raise ValueError(f"look {k!r} must be one of {LOOKS.get(k, ())}")
    return out


def _check_data(cmd: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    data = {**current}
    if "gauges" in cmd:
        g = list(cmd["gauges"] or [])
        if len(g) != 2 or any(x not in DATA_QTYS for x in g):
            raise ValueError(f"gauges must be two of {DATA_QTYS}")
        data["gauges"] = g
    if "extra" in cmd:
        e = list(cmd["extra"] or [])
        if any(x not in DATA_QTYS or x == "none" for x in e):
            raise ValueError(f"extra must be among {DATA_QTYS[:-1]}")
        data["extra"] = e
    if "icon" in cmd:
        data["icon"] = bool(cmd["icon"])
    return data


#: What a saved preset can hold, and the director keys of each part.
PRESET_PARTS: dict[str, tuple[str, ...]] = {
    "look": ("look",),              # font, readout, gauge, motion, finish, tint, vignette, bounce
    "elements": ("show",),          # which graphics are on
    "scene": ("theme", "layout", "units"),
    "data": ("data",),                # what the gauges and the stat line show
}


#: Fonts we may not redistribute but can use when the computer has them: served to the page
#: from where they are installed (the page falls back to a bundled look-alike).
SYSTEM_FONTS: dict[str, tuple[str, ...]] = {
    "century-gothic": ("Century Gothic.ttf", "GOTHIC.TTF", "CenturyGothic.ttf", "Century Gothic.otf"),
    "century-gothic-bold": ("Century Gothic Bold.ttf", "GOTHICB.TTF", "CenturyGothic-Bold.ttf",
                            "Century Gothic Bold.otf"),
}


def font_dirs(extra: list[str] | tuple[str, ...] = ()) -> list[Path]:
    """Where installed fonts live on macOS, Windows and Linux (plus Microsoft Office's own)."""
    import glob
    import os

    home = Path.home()
    dirs = [*map(Path, extra), home / "Library/Fonts", Path("/Library/Fonts"),
            Path("/System/Library/Fonts/Supplemental"), home / ".fonts", home / ".local/share/fonts",
            Path("/usr/share/fonts/truetype/msttcorefonts"), Path("/usr/share/fonts/TTF")]
    dirs += [Path(p) for p in sorted(glob.glob("/Applications/Microsoft *.app/Contents/Resources/DFonts"))]
    for env, sub in (("WINDIR", "Fonts"), ("LOCALAPPDATA", "Microsoft/Windows/Fonts")):
        if os.environ.get(env):
            dirs.append(Path(os.environ[env]) / sub)
    return [d for d in dirs if d.is_dir()]


def find_system_font(key: str, extra: list[str] | tuple[str, ...] = ()) -> Path | None:
    names = {n.lower() for n in SYSTEM_FONTS.get(key, ())}
    for d in font_dirs(extra):
        for f in d.iterdir():
            if f.name.lower() in names and f.is_file():
                return f
    return None


class DirectorRule(BaseModel):
    """On flight ``event`` (of ``vehicle``, any if unset): cut to ``program`` (and ``pip``).

    With ``hold_s``, cut back to ``then`` (default: the previous program) afterwards.
    """

    event: str
    vehicle: str | None = None
    program: str
    pip: str | None = None
    hold_s: float | None = None
    then: str | None = None


SCENE_LABELS = {"map": "FLIGHT MAP", "3d": "3D TRAJECTORY"}

DEFAULT_RULES = [
    # Liftoff on the ground tracking camera if there is one (else the booster's view down).
    DirectorRule(event="liftoff", program="@ground|@booster", pip="@booster|@sustainer"),
    DirectorRule(event="separation", program="@sustainer", pip="@ground|@booster"),
    DirectorRule(event="apogee", vehicle="booster", program="@booster", pip="@sustainer",
                 hold_s=6, then="@sustainer"),
    DirectorRule(event="main", vehicle="booster", program="@booster", pip="@sustainer",
                 hold_s=10, then="@sustainer"),
    # Sustainer apogee: show the whole flight path in 3D for a moment, then back aboard.
    DirectorRule(event="apogee", vehicle="sustainer", program="scene:3d|@sustainer",
                 pip="@sustainer|@booster", hold_s=12, then="@sustainer"),
    DirectorRule(event="main", vehicle="sustainer", program="@sustainer", pip="@booster"),
]


class AutoReplay(BaseModel):
    """After flight ``event`` (of ``vehicle``, any if unset), wait ``delay_s`` and replay
    ``camera`` from ``before_s`` before to ``after_s`` after the event at ``speed``."""

    event: str
    vehicle: str | None = None
    camera: str = "@ground|@booster|@sustainer"
    before_s: float = 2.0
    after_s: float = 5.0
    delay_s: float = 12.0
    speed: float = 0.4
    label: str | None = None


DEFAULT_REPLAYS = [AutoReplay(event="liftoff")]


class OverlayOptions(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    push_hz: float = 10.0
    mjpeg_fps: float = 30.0
    jpeg_quality: int = 80
    patterns: list[str] = ["telemetry.*", "position.*", "tracker.*", "autoaim.*", "stream.*",
                           "vehicle.*", "mission.*", "poll.*"]
    #: Folder with replacement page files (``index.html``, ``overlay.css``, ``overlay.js``).
    web_dir: Path | None = None
    #: Offline maps for the mini-map (default: ``ui_settings.maps_dir``).
    maps_dir: Path | None = None
    # ---- director defaults (the Stream panel changes them live)
    theme: str = "orbit"
    layout: str = "pip"
    units: str | None = None  # default: ui_settings.units
    program: str | None = None  # camera name; default: the first camera
    pip: str | None = None
    auto_director: bool = True
    director_rules: list[DirectorRule] = DEFAULT_RULES
    show: dict[str, bool] = {}
    #: Look of the graphics (see LOOKS), e.g. {font: broadcast, readout: segment, finish: crt},
    #: or a preset from LOOK_PRESETS, e.g. {preset: mission_control} (other keys override it).
    look: dict[str, Any] = {}
    #: What the stage gauges show, e.g. {gauges: [speed, accel], extra: [mach, apogee], icon: false}.
    data: dict[str, Any] = {}
    #: Where your saved presets (save_preset) are kept; shared by every config on this computer.
    presets_file: str = Field(default_factory=lambda: os.environ.get(
        "HELIOS_PRESETS_FILE", "~/.helios_gs/stream_presets.json"))
    #: Saved preset to apply at startup, e.g. "Launch day".
    start_preset: str | None = None
    #: Extra folders to look for installed fonts in (e.g. where Century Gothic is).
    font_dirs: list[str] = []
    #: Hide telemetry dropouts on the stream: between measurements the page predicts the
    #: flight (thrust → coast → descent physics) and blends corrections in, so skippy data
    #: looks continuous and "SIGNAL LOST" is not shown. The ground station still shows the truth.
    hide_dropouts: bool = True
    #: Longest gap to predict across (s); after that the numbers hold.
    bridge_s: float = 20.0
    #: How long a correction takes to blend in when data comes back (s).
    blend_s: float = 0.5
    #: Show "SIGNAL LOST" after a gap this long (s); 0 = never on the stream.
    signal_lost_after_s: float = 0.0
    #: Gauge full-scale values (SI: m, m/s) per stage for the broadcast gauges.
    gauge_max: dict[str, dict[str, float]] = {
        "sustainer": {"alt": 27_500.0, "speed": 900.0},
        "booster": {"alt": 4_600.0, "speed": 450.0},
    }
    #: Timeline half-width (s) and the event-label language.
    timeline_s: float = 120.0
    # ---- instant replay
    #: Seconds of every camera kept for replays (0 = no replay buffer).
    replay_s: float = 30.0
    replay_fps: float = 12.0
    replay_width: int = 960
    #: Automatic replays after flight events (needs the auto-director on). [] = none.
    auto_replays: list[AutoReplay] = DEFAULT_REPLAYS
    #: Graphics scenes the director can cut to like cameras ("scene:map", "scene:3d").
    scenes: list[str] = ["map", "3d"]


@register_plugin("overlay")
class OverlayServer(Plugin):
    """Broadcast overlay page, director, live-state websocket, MJPEG video and map tiles for OBS."""

    Options = OverlayOptions
    stop_order = 50

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.latest: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()  # re-entrant: commands call helpers that lock too
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self.url = f"http://{self.opts.host}:{self.opts.port}"
        o = self.opts
        self.director: dict[str, Any] = {
            "theme": o.theme if o.theme in THEMES else "orbit",
            "layout": o.layout if o.layout in LAYOUTS else "pip",
            "units": o.units,
            "program": o.program, "pip": o.pip,
            "auto": o.auto_director,
            "show": {e: bool(o.show.get(e, True)) for e in ELEMENTS},
            "look": _initial_look(o.look),
            "data": _check_data({k: v for k, v in o.data.items() if k in ("gauges", "extra", "icon")},
                                dict(DEFAULT_DATA)),
            "message": None,
            "last_cut": None,
            "replay": None,
        }
        from .replay import ReplayBuffer

        self.replay = ReplayBuffer(o.replay_s, o.replay_fps, o.replay_width) if o.replay_s > 0 else None
        self._pending_replays: list[tuple[float, AutoReplay, float]] = []  # (due, rule, event wall time)
        self._revert: tuple[float, str, str | None] | None = None  # (at, program, pip)
        self._tiles: Any = None
        self._tiles_checked = False
        self.presets: dict[str, dict[str, Any]] = self._read_presets()
        if o.start_preset:
            try:
                self._apply_preset(o.start_preset)
            except ValueError as e:
                self.log.warning("start_preset: %s", e)

    # ------------------------------------------------------------ saved presets
    @property
    def presets_path(self) -> Path:
        return Path(self.opts.presets_file).expanduser()

    def _read_presets(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads(self.presets_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            self.log.warning("presets file %s unreadable: %s", self.presets_path, e)
            return {}
        return {str(k): v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}

    def _write_presets(self) -> None:
        path = self.presets_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.presets, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(path)  # never a half-written file

    def _save_preset(self, name: str, parts: list[str] | None) -> None:
        name = str(name or "").strip()[:60]
        if not name:
            raise ValueError("preset needs a name")
        parts = list(parts or PRESET_PARTS)
        bad = [p for p in parts if p not in PRESET_PARTS]
        if bad:
            raise ValueError(f"preset parts must be among {tuple(PRESET_PARTS)}")
        d = self.director
        preset: dict[str, Any] = {}
        for part in parts:
            for key in PRESET_PARTS[part]:
                v = d.get(key)
                preset[key] = dict(v) if isinstance(v, dict) else v
        self.presets[name] = preset
        self._write_presets()

    def _apply_preset(self, name: str) -> None:
        """Apply what the preset holds (only those parts); unknown values are skipped."""
        self.presets = self._read_presets() or self.presets  # edited by hand or by another station
        p = self.presets.get(name)
        if p is None:
            raise ValueError(f"no saved preset {name!r}")
        d = self.director
        if isinstance(p.get("look"), dict):
            for k, v in p["look"].items():
                try:
                    d["look"].update(_check_look({k: v}))
                except ValueError:
                    pass  # a setting this version doesn't have
        if isinstance(p.get("data"), dict):
            try:
                d["data"] = _check_data(p["data"], d["data"])
            except ValueError:
                pass
        if isinstance(p.get("show"), dict):
            d["show"].update({k: bool(v) for k, v in p["show"].items() if k in ELEMENTS})
        if p.get("theme") in THEMES:
            d["theme"] = p["theme"]
        if p.get("layout") in LAYOUTS:
            d["layout"] = p["layout"]
        if "units" in p and p["units"] in ("imperial", "metric", None):
            d["units"] = p["units"]

    # ---------------------------------------------------------------- cameras
    def cameras(self) -> list[dict[str, Any]]:
        app = self.ctx.app
        out = []
        for p in (app.plugins.values() if app else []):
            if p.type_name == "video":
                age = time.time() - p.latest_t if getattr(p, "latest_t", 0) else None
                label = p.name.replace("_", " ").upper()
                mount = getattr(getattr(p, "opts", None), "mount", "onboard")
                out.append({"name": p.name, "vehicle": p.vehicle, "label": label, "mount": mount,
                            "age_s": None if age is None else round(age, 2)})
        for sc in self.opts.scenes:
            if sc in SCENE_LABELS:
                out.append({"name": f"scene:{sc}", "vehicle": None, "label": SCENE_LABELS[sc],
                            "mount": "scene", "age_s": 0.0})
        return out

    def resolve_camera(self, ref: str | None, exclude: str | None = None) -> str | None:
        """Camera reference -> camera name, or ``None``.

        * a camera name: itself, if it exists
        * ``@sustainer`` / ``@booster``: that stage's onboard camera (any of its
          cameras if it has no onboard one)
        * ``@ground``: the first ground camera; ``@ground:sustainer``: the ground
          camera following that stage
        * ``a|b|c``: the first alternative that resolves (and isn't ``exclude``)
        """
        if not ref:
            return None
        cams = [c for c in self.cameras() if c["name"] != exclude]
        for alt in ref.split("|"):
            alt = alt.strip()
            if alt.startswith("@"):
                key, _, stage = alt[1:].partition(":")
                if key == "ground":
                    pick = [c for c in cams if c.get("mount") == "ground"
                            and (not stage or c["vehicle"] == stage)]
                else:
                    mine = [c for c in cams if c["vehicle"] == key]
                    pick = [c for c in mine if c.get("mount", "onboard") == "onboard"] or mine
                if pick:
                    return pick[0]["name"]
            elif any(c["name"] == alt for c in cams):
                return alt
        return None

    # --------------------------------------------------------------- director
    def director_state(self) -> dict[str, Any]:
        with self._lock:
            d = dict(self.director)
            d["show"] = dict(d["show"])
            d["look"] = dict(d["look"])
            d["data"] = {k: (list(v) if isinstance(v, list) else v) for k, v in d["data"].items()}
        cams = self.cameras()
        names = [c["name"] for c in cams]
        if d["program"] not in names:
            d["program"] = names[0] if names else None
        if d["pip"] not in names or d["pip"] == d["program"]:
            d["pip"] = next((n for n in names if n != d["program"]), None)
        msg = d.get("message")
        if msg and msg.get("until") and msg["until"] < time.time():
            d["message"] = None
        d["cameras"] = cams
        d["themes"], d["layouts"], d["elements"] = list(THEMES), list(LAYOUTS), list(ELEMENTS)
        d["looks"] = {k: list(v) for k, v in LOOKS.items()}
        d["look_presets"] = {k: dict(v) for k, v in LOOK_PRESETS.items()}
        d["look_numbers"] = {k: list(v) for k, v in LOOK_NUMBERS.items()}
        d["data_qtys"] = list(DATA_QTYS)
        d["presets"] = {name: [part for part, keys in PRESET_PARTS.items() if any(k in p for k in keys)]
                        for name, p in sorted(self.presets.items())}
        return d

    def _cut(self, program: str | None, pip: str | None, why: str) -> None:
        if program:
            self.director["program"] = program
        if pip is not None:
            self.director["pip"] = pip or None
        self.director["last_cut"] = {"t": time.time(), "why": why}
        self.count("cuts")

    def _on_event(self, ev: dict[str, Any]) -> None:
        if not self.director["auto"]:
            return
        if self.replay is not None:
            t_ev = float(ev.get("t_wall") or time.time())
            for rp in self.opts.auto_replays:
                if rp.event == ev.get("event") and (not rp.vehicle or rp.vehicle == ev.get("vehicle")):
                    if not any(p[1] is rp and abs(p[2] - t_ev) < 3 for p in self._pending_replays):
                        self._pending_replays.append((t_ev + rp.delay_s, rp, t_ev))
        for r in self.opts.director_rules:
            if r.event != ev.get("event") or (r.vehicle and r.vehicle != ev.get("vehicle")):
                continue
            prog = self.resolve_camera(r.program)
            if not prog:
                continue
            pip = self.resolve_camera(r.pip, exclude=prog) if r.pip else None
            prev = (self.director["program"], self.director["pip"])
            self._cut(prog, pip or "", f"auto: {ev.get('vehicle', '')} {ev.get('event')}")
            if r.hold_s:
                back = self.resolve_camera(r.then) if r.then else prev[0]
                self._revert = (time.time() + r.hold_s, back or prev[0], prev[1] if not r.then else None)
            else:
                self._revert = None
            break

    def _tick_director(self) -> None:
        now = time.time()
        rp = self.director.get("replay")
        if rp and now >= rp["until"]:
            self.director["replay"] = None
        due = [p for p in self._pending_replays if p[0] <= now]
        if due:
            self._pending_replays = [p for p in self._pending_replays if p[0] > now]
            for _, rule, t_ev in due[-1:]:
                label = rule.label or rule.event.replace("_", " ").upper()
                try:
                    self.start_replay(rule.camera, t_ev - rule.before_s, t_ev + rule.after_s,
                                      rule.speed, label)
                except ValueError as e:
                    self.log.info("auto replay skipped: %s", e)
        with self._lock:
            rv = self._revert
            if rv and time.time() >= rv[0] and self.director["auto"]:
                self._revert = None
                prog, pip = rv[1], rv[2]
                if pip is None and prog:  # keep the other camera in the PiP
                    pip = next((c["name"] for c in self.cameras() if c["name"] != prog), "")
                self._cut(prog, pip, "auto: hold over")

    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        with self._lock:
            d = self.director
            if c == "set_program":
                cam = self.resolve_camera(cmd.get("camera"))
                if not cam:
                    raise ValueError(f"no camera {cmd.get('camera')!r}")
                d["auto"] = False if cmd.get("manual", True) else d["auto"]
                self._revert = None
                self._cut(cam, None, "manual")
            elif c == "set_pip":
                ref = cmd.get("camera")
                cam = self.resolve_camera(ref) if ref else ""
                if ref and not cam:
                    raise ValueError(f"no camera {ref!r}")
                d["pip"] = cam or None
            elif c == "swap":
                d["program"], d["pip"] = d["pip"] or d["program"], d["program"]
                d["auto"] = False
            elif c == "set_layout":
                if cmd.get("layout") not in LAYOUTS:
                    raise ValueError(f"layout must be one of {LAYOUTS}")
                d["layout"] = cmd["layout"]
            elif c == "set_theme":
                if cmd.get("theme") not in THEMES:
                    raise ValueError(f"theme must be one of {THEMES}")
                d["theme"] = cmd["theme"]
            elif c == "set_look":  # preset=name; key, value; or look={key: value, ...}
                changes: dict[str, Any] = {}
                if cmd.get("preset"):
                    if cmd["preset"] not in LOOK_PRESETS:
                        raise ValueError(f"preset must be one of {tuple(LOOK_PRESETS)}")
                    changes = default_look() | LOOK_PRESETS[cmd["preset"]]
                changes |= dict(cmd.get("look") or {})
                if cmd.get("key"):
                    changes[cmd["key"]] = cmd.get("value")
                d["look"].update(_check_look(changes))
            elif c == "set_data":  # gauges=[a, b], extra=[...], icon=bool
                d["data"] = _check_data(cmd, d["data"])
            elif c == "set_units":
                d["units"] = cmd.get("units") if cmd.get("units") in ("imperial", "metric") else None
            elif c == "show":
                el = cmd.get("element")
                if el not in ELEMENTS:
                    raise ValueError(f"element must be one of {ELEMENTS}")
                d["show"][el] = bool(cmd.get("on", True))
            elif c == "message":
                secs = float(cmd.get("seconds") or 0)
                d["message"] = {"text": str(cmd.get("text", ""))[:200], "sub": str(cmd.get("sub", ""))[:200],
                                "t": time.time(), "until": time.time() + secs if secs > 0 else None}
            elif c == "clear_message":
                d["message"] = None
            elif c == "replay":  # camera?, seconds (the last N, default 8) or start/end, speed, label
                end = float(cmd["end"]) if cmd.get("end") is not None else time.time()
                start = (float(cmd["start"]) if cmd.get("start") is not None
                         else end - float(cmd.get("seconds") or 8.0))
                self.start_replay(cmd.get("camera"), start, end, float(cmd.get("speed", 0.5)),
                                  str(cmd.get("label", "")))
            elif c == "save_preset":  # name, parts=[look, elements, scene] (default all)
                self._save_preset(cmd.get("name", ""), cmd.get("parts"))
            elif c == "load_preset":
                self._apply_preset(str(cmd.get("name", "")))
            elif c == "delete_preset":
                if self.presets.pop(str(cmd.get("name", "")), None) is None:
                    raise ValueError(f"no saved preset {cmd.get('name')!r}")
                self._write_presets()
            elif c == "stop_replay":
                self.director["replay"] = None
            elif c == "auto":
                d["auto"] = bool(cmd.get("on", True))
                self._revert = None
            else:
                super().handle_command(cmd)
                return
        self.publish("director", self.director_state())

    # --------------------------------------------------------------- state cache
    def on_start(self) -> None:
        self.subscribe(*self.opts.patterns, "event.*", handler=self._on_msgs, maxsize=20_000)
        self.accept_commands()
        if self.replay is not None:
            self.spawn(self._replay_loop, name=f"{self.name}-replay")

    def _video_plugins(self) -> dict[str, Any]:
        app = self.ctx.app
        return {p.name: p for p in (app.plugins.values() if app else []) if p.type_name == "video"}

    def _replay_loop(self) -> None:
        assert self.replay is not None
        period = 0.5 / self.replay.fps
        while not self.sleep(period):
            try:
                self.replay.capture(self._video_plugins())
            except Exception as e:  # noqa: BLE001 - never let replay take the overlay down
                self.log.warning("replay buffer: %s", e)
                self.sleep(1.0)

    def start_replay(self, camera: str | None = None, start: float | None = None, end: float | None = None,
                     speed: float = 0.5, label: str = "") -> dict[str, Any] | None:
        """Freeze a clip and put it on air. Times are wall clock; default: the last 8 s."""
        if self.replay is None:
            raise ValueError("replay is off (replay_s: 0)")
        cam = self.resolve_camera(camera) if camera else self.director_state()["program"]
        if not cam:
            raise ValueError(f"no camera {camera!r}")
        end = time.time() if end is None else end
        start = end - 8.0 if start is None else start
        clip = self.replay.clip(cam, start, end, speed, label)
        if clip is None:
            self.log.info("no frames of %s to replay", cam)
            return None
        now = time.time()
        self.director["replay"] = {"id": clip.id, "camera": cam, "label": label, "speed": clip.speed,
                                   "start": now, "until": now + clip.duration_s + 0.4,
                                   "duration_s": round(clip.duration_s, 2)}
        self.count("replays")
        return self.director["replay"]

    def _on_msgs(self, msgs: list[Message]) -> None:
        with self._lock:
            for m in msgs:
                cat, _, name = m.topic.partition(".")
                if cat == "event":
                    if name == "milestone":
                        self.milestones = (getattr(self, "milestones", []) + [m.data])[-30:]
                    elif name == "announce":
                        self.caption = m.data
                    elif name == "announce_audio":
                        self._announce_audio(m.data)
                    elif name == "announce_flush":
                        self.audio_flush = (m.data or {}).get("t_wall")
                        self.audio = []
                    else:
                        self._on_event(m.data)
                    continue
                self.latest.setdefault(cat, {})[name] = m.data
                if cat == "vehicle" and isinstance(m.data, dict):
                    self._track(name, m.data)
                    self._profile(name, m.data)
                if cat == "mission" and m.data.get("mode") == "idle" and not m.data.get("events"):
                    self._revert = None
                    self.milestones = []
                    self.tracks = {}
                    self.profiles = {}

    def _announce_audio(self, d: Any) -> None:
        """Announcer line rendered to a WAV: the page plays it (voice on the stream)."""
        if not isinstance(d, dict) or "id" not in d or "file" not in d:
            return
        if (d.get("t_wall") or 0) < (getattr(self, "audio_flush", None) or 0):
            return  # announced before the flight was recycled
        files = getattr(self, "_audio_files", None)
        if files is None:
            files = self._audio_files = {}
        key = str(d["id"])
        files[key] = Path(d["file"])
        for old in list(files)[:-50]:
            del files[old]
        self.audio = (getattr(self, "audio", []) + [
            {"id": d["id"], "url": f"/audio/{key}.wav", "t_wall": d.get("t_wall"),
             "kind": d.get("kind"), "priority": d.get("priority", 50),
             "max_age": d.get("max_age", 10.0)}])[-10:]

    def _profile(self, v: str, st: dict[str, Any]) -> None:
        """Altitude and speed over time per stage ([t_wall, alt, speed], 4 per second at
        most) for pages that join late: the altitude traces then show the whole flight."""
        alt = st.get("alt_agl")
        if alt is None or st.get("phase") in (None, "pad"):
            return
        prof = getattr(self, "profiles", None)
        if prof is None:
            prof = self.profiles = {}
        pr = prof.setdefault(v, [])
        now = time.time()
        if pr and now - pr[-1][0] < 0.25:
            return
        pr.append([round(now, 2), round(float(alt), 1), round(float(st.get("speed") or 0.0), 1)])
        if len(pr) > 8000:
            del pr[::2]

    def _track(self, v: str, st: dict[str, Any]) -> None:
        """Flight path per stage ([lon, lat, alt_agl], thinned) for pages that join late."""
        lat, lon, alt = st.get("lat"), st.get("lon"), st.get("alt_agl")
        if lat is None or lon is None or st.get("phase") in (None, "pad"):
            return
        tracks = getattr(self, "tracks", None)
        if tracks is None:
            tracks = self.tracks = {}
        tr = tracks.setdefault(v, [])
        alt = float(alt or 0.0)
        if tr:
            plon, plat, palt = tr[-1]
            if abs(plon - lon) + abs(plat - lat) < 2e-5 and abs(palt - alt) < 15:
                return
        tr.append([round(lon, 7), round(lat, 7), round(alt, 1)])
        if len(tr) > 6000:
            del tr[::2]  # keep the whole flight, at half the density

    def site(self) -> dict[str, Any]:
        app = self.ctx.app
        if app is None:
            return {}
        st = app.config.station
        loc = st.location.model_dump() if st.location else None
        pad = st.pad.model_dump() if getattr(st, "pad", None) else loc
        return {"pad": pad, "station": loc, "mission_name": getattr(st, "mission_name", ""),
                "station_name": st.name, "logo": bool(getattr(st, "logo", None)),
                "units": getattr(app.config.ui_settings, "units", "imperial"),
                "colors": {"sustainer": getattr(app.config.ui_settings, "sustainer_color", None),
                           "booster": getattr(app.config.ui_settings, "booster_color", None)},
                "map": self._map_info(), "gauge_max": self.opts.gauge_max,
                "timeline_s": self.opts.timeline_s, "milestones": self._milestone_list(),
                "predict": {"enabled": self.opts.hide_dropouts, "bridge_s": self.opts.bridge_s,
                            "blend_s": self.opts.blend_s, "lost_after_s": self.opts.signal_lost_after_s}}

    def _milestone_list(self) -> list[dict[str, Any]]:
        """Milestones configured in a ``milestones`` plugin (for the altitude ladder)."""
        app = self.ctx.app
        for p in (app.plugins.values() if app else []):
            if p.type_name == "milestones":
                return [ms.model_dump() for ms in p.opts.milestones]
        return []

    def state_json(self, max_age_s: float = 0.0) -> str:
        """Everything the page needs, as JSON. With ``max_age_s``, reuse a snapshot that
        recent (several browser clients then share one encode per push)."""
        now = time.monotonic()
        cached = getattr(self, "_state_cache", None)
        if max_age_s > 0 and cached and now - cached[0] < max_age_s:
            return cached[1]
        self._tick_director()
        with self._lock:
            snap = {k: dict(v) for k, v in self.latest.items()}
        snap["t"] = time.time()
        app = self.ctx.app
        snap["vehicles"] = app.vehicles() if app else {}
        snap["director"] = self.director_state()
        snap["site"] = self.site()
        snap["milestones"] = list(getattr(self, "milestones", []))
        snap["caption"] = getattr(self, "caption", None)
        snap["audio"] = list(getattr(self, "audio", []))
        snap["audio_flush"] = getattr(self, "audio_flush", None)
        out = json.dumps(snap, default=_json_default)
        self._state_cache = (now, out)
        return out

    # ------------------------------------------------------------------ tiles
    def _store(self) -> Any:
        if not self._tiles_checked:
            self._tiles_checked = True
            from ..maps.tiles import TileStore

            app = self.ctx.app
            d = self.opts.maps_dir or (app.config.ui_settings.maps_dir if app else Path("maps"))
            files = sorted(Path(d).glob("*.mbtiles")) if Path(d).is_dir() else []
            files.sort(key=lambda p: ("imagery" not in p.name, "topo" in p.name))
            if files:
                try:
                    self._tiles = TileStore(files[0])
                except OSError as e:
                    self.log.warning("map %s: %s", files[0], e)
        return self._tiles

    def _map_info(self) -> dict[str, Any] | None:
        if hasattr(self, "_map_info_cache"):
            return self._map_info_cache
        s = self._store()
        if s is None:
            self._map_info_cache = None
            return None
        zr = s.zoom_range()
        meta = s.metadata()
        self._map_info_cache: dict[str, Any] | None = {
            "minzoom": zr[0] if zr else 0, "maxzoom": zr[1] if zr else 0,
            "attribution": meta.get("attribution", "")}
        return self._map_info_cache

    # -------------------------------------------------------------------- server
    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except OSError as e:
            self.set_state(State.ERROR, f"cannot bind {self.url}: {e}")
            self._ready.set()
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        app = web.Application()
        app.add_routes([
            web.get("/", self._index),
            web.get("/static/{file}", self._static),
            web.get("/static/fonts/{file}", self._font),
            web.get("/fonts/system/{key}", self._system_font),
            web.get("/ws", self._ws),
            web.get("/api/state", self._api_state),
            web.get("/api/director", self._api_director),
            web.get("/video/{name}.mjpg", self._mjpeg),
            web.get("/video/{name}.jpg", self._jpeg),
            web.get("/tiles/{z}/{x}/{y}", self._tile),
            web.get("/brand/logo", self._logo),
            web.get("/audio/{id}.wav", self._audio),
            web.get("/replay/{id}.mjpg", self._replay_mjpeg),
            web.get("/api/tracks", self._api_tracks),
            web.get("/api/profile", self._api_profile),
        ])
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.opts.host, self.opts.port)
        await site.start()
        if self.opts.port == 0:  # bound to any free port: report the real one
            server = getattr(site, "_server", None)
            if server is not None and server.sockets:
                self.url = f"http://{self.opts.host}:{server.sockets[0].getsockname()[1]}"
        self.set_state(State.OK, self.url)
        self.log.info("overlay at %s/", self.url)
        self._ready.set()
        try:
            last_pub = 0.0
            while not self.stopping:
                await asyncio.sleep(0.1)
                self._tick_director()
                if time.monotonic() - last_pub >= 1.0:  # director state for the UI and recordings
                    last_pub = time.monotonic()
                    self.publish("director", self.director_state())
        finally:
            await runner.cleanup()
            if self._tiles is not None:
                self._tiles.close()

    def wait_ready(self, timeout: float = 5.0) -> bool:
        return self._ready.wait(timeout)

    def _web_file(self, name: str) -> Path | None:
        for d in (self.opts.web_dir, WEB_DIR):
            if d is not None:
                f = (Path(d) / name).resolve()
                if f.parent == Path(d).resolve() and f.is_file():  # no path traversal
                    return f
        return None

    async def _index(self, request: web.Request) -> web.Response:
        f = self._web_file("index.html")
        if f is None:
            raise web.HTTPNotFound(text="overlay page missing")
        return web.Response(text=f.read_text(encoding="utf-8"), content_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    async def _static(self, request: web.Request) -> web.Response:
        name = request.match_info["file"]
        f = self._web_file(name)
        if f is None:
            raise web.HTTPNotFound()
        types = {".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml",
                 ".png": "image/png", ".woff2": "font/woff2", ".html": "text/html"}
        return web.Response(body=f.read_bytes(), content_type=types.get(f.suffix, "application/octet-stream"),
                            headers={"Cache-Control": "no-cache"})

    async def _system_font(self, request: web.Request) -> web.Response:
        key = request.match_info["key"]
        cache = self.__dict__.setdefault("_sysfonts", {})
        if key not in cache:
            cache[key] = find_system_font(key, self.opts.font_dirs) if key in SYSTEM_FONTS else None
        f = cache[key]
        if f is None:
            raise web.HTTPNotFound(text="font not installed")
        ctype = "font/otf" if f.suffix.lower() == ".otf" else "font/ttf"
        return web.Response(body=f.read_bytes(), content_type=ctype,
                            headers={"Cache-Control": "max-age=86400"})

    async def _font(self, request: web.Request) -> web.Response:
        name = request.match_info["file"]
        d = (WEB_DIR / "fonts").resolve()
        f = (d / name).resolve()
        if f.parent != d or f.suffix not in (".ttf", ".woff2") or not f.is_file():
            raise web.HTTPNotFound()
        ctype = "font/ttf" if f.suffix == ".ttf" else "font/woff2"
        return web.Response(body=f.read_bytes(), content_type=ctype,
                            headers={"Cache-Control": "max-age=86400"})

    async def _api_tracks(self, request: web.Request) -> web.Response:
        with self._lock:
            data = {k: list(v) for k, v in getattr(self, "tracks", {}).items()}
        return web.Response(text=json.dumps(data), content_type="application/json")

    async def _api_profile(self, request: web.Request) -> web.Response:
        with self._lock:
            data = {k: list(v) for k, v in getattr(self, "profiles", {}).items()}
        return web.Response(text=json.dumps(data), content_type="application/json")

    async def _api_director(self, request: web.Request) -> web.Response:
        return web.Response(text=json.dumps(self.director_state(), default=_json_default),
                            content_type="application/json")

    async def _tile(self, request: web.Request) -> web.Response:
        try:
            z, x = int(request.match_info["z"]), int(request.match_info["x"])
            y = int(request.match_info["y"].split(".")[0])
        except ValueError as e:
            raise web.HTTPBadRequest() from e
        store = self._store()
        data = store.get(z, x, y) if store is not None else None
        if not data:
            raise web.HTTPNotFound()
        ctype = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
        return web.Response(body=data, content_type=ctype, headers={"Cache-Control": "max-age=86400"})

    async def _logo(self, request: web.Request) -> web.Response:
        app = self.ctx.app
        logo = getattr(app.config.station, "logo", None) if app else None
        if not logo or not Path(logo).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(Path(logo))

    async def _audio(self, request: web.Request) -> web.Response:
        # Only files the announcer published: the id is a key, never a path.
        path = getattr(self, "_audio_files", {}).get(request.match_info["id"])
        if path is None or not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "max-age=3600"})

    async def _api_state(self, request: web.Request) -> web.Response:
        return web.Response(text=self.state_json(), content_type="application/json")

    async def _ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=10)
        await ws.prepare(request)
        self.count("ws_clients")
        period = 1.0 / self.opts.push_hz

        async def drain_incoming() -> None:
            # Reading is required so close frames from the client are answered
            # promptly (otherwise the browser waits out its close timeout).
            async for _ in ws:
                pass

        reader = asyncio.create_task(drain_incoming())
        try:
            while not ws.closed and not reader.done() and not self.stopping:
                await ws.send_str(self.state_json(max_age_s=period * 0.5))
                await asyncio.sleep(period)
        except (ConnectionResetError, RuntimeError):
            pass
        finally:
            reader.cancel()
            await ws.close()
        return ws

    def _video_plugin(self, name: str) -> Any:
        app = self.ctx.app
        p = app.plugins.get(name) if app else None
        if p is None or not hasattr(p, "latest"):
            raise web.HTTPNotFound(text=f"no video source {name!r}")
        return p

    def _encode(self, frame: Any) -> bytes:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.opts.jpeg_quality])
        return buf.tobytes() if ok else b""

    async def _jpeg(self, request: web.Request) -> web.Response:
        p = self._video_plugin(request.match_info["name"])
        if p.latest is None:
            raise web.HTTPServiceUnavailable(text="no frame yet")
        data = await asyncio.get_running_loop().run_in_executor(None, self._encode, p.latest)
        return web.Response(body=data, content_type="image/jpeg")

    async def _replay_mjpeg(self, request: web.Request) -> web.StreamResponse:
        """A frozen clip, paced at its replay speed; the stream ends on the last frame."""
        try:
            clip = self.replay.clips[int(request.match_info["id"])] if self.replay else None
        except (KeyError, ValueError):
            clip = None
        if clip is None:
            raise web.HTTPNotFound()
        resp = web.StreamResponse(headers={
            "Content-Type": "multipart/x-mixed-replace; boundary=frame", "Cache-Control": "no-cache"})
        await resp.prepare(request)
        t_first, t_start = clip.frames[0][0], time.monotonic()
        try:
            for t, jpg in clip.frames:
                wait = (t - t_first) / clip.speed - (time.monotonic() - t_start)
                if wait > 0:
                    await asyncio.sleep(wait)
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
        except (ConnectionResetError, RuntimeError):
            pass
        return resp

    async def _mjpeg(self, request: web.Request) -> web.StreamResponse:
        p = self._video_plugin(request.match_info["name"])
        resp = web.StreamResponse(headers={
            "Content-Type": "multipart/x-mixed-replace; boundary=frame",
            "Cache-Control": "no-cache"})
        await resp.prepare(request)
        loop = asyncio.get_running_loop()
        period = 1.0 / self.opts.mjpeg_fps
        last_t = 0.0
        try:
            while not self.stopping:
                frame, t = p.latest, p.latest_t
                if frame is None or t == last_t:
                    await asyncio.sleep(period / 2)
                    continue
                last_t = t
                # JPEG encoding releases the GIL; do it off the event loop.
                jpg = await loop.run_in_executor(None, self._encode, frame)
                await resp.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                 + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                self.count("mjpeg_frames")
                await asyncio.sleep(period)
        except (ConnectionResetError, RuntimeError):
            pass
        return resp
