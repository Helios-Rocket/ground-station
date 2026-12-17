"""Flight panels: Map, Attitude (navball + 3D), Gauges and Timeline (mission clock).

All read the fused ``vehicle.<stage>`` / ``mission.*`` / ``event.flight`` topics
from the ``flight_state`` service, so they work with any mix of radios.
"""

from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .. import units as U
from . import theme
from .instruments import ArcGauge, NavballWidget, Rocket3DWidget
from .mapview import MapView, find_maps, open_store
from .options import Opt
from .panels import VEHICLE_COLORS, Panel, regrid

STAGES = ("sustainer", "booster")


def vcolor(v: str) -> QColor:
    return QColor(VEHICLE_COLORS.get(v, "#cfd8dc"))


def velocity_enu(st: dict[str, Any]) -> tuple[float, float, float] | None:
    vv = st.get("vvel")
    if vv is None:
        return None
    return (st.get("ve") or 0.0, st.get("vn") or 0.0, vv)


def flight_plugin(api: Any) -> str | None:
    names = api.plugin_names("flight_state")
    return names[0] if names else None


# ========================================================================= MAP
class MapPanel(Panel):
    """Offline map: both stages, trails, pad/GS, range rings, tracker beams, landing estimates."""

    title = "Map"

    def __init__(self, api: Any):
        self.maps = find_maps(api.ui_settings.maps_dir)
        super().__init__(api)
        self.sub = api.subscribe("vehicle.*", "tracker.*", "event.flight", "mission.*")
        self.view = MapView(None)
        self.view.pad, self.view.station = api.pad_location, api.station_location
        if self.view.pad:
            self.view.set_view(self.view.pad["lon"], self.view.pad["lat"], 12.5)
        self.follow = QComboBox()
        for f in ("both", "sustainer", "booster", "off"):
            self.follow.addItem(f"Follow: {f}", f)
        self.follow.currentIndexChanged.connect(lambda _i: self._set_follow(self.follow.currentData()))
        fit = QPushButton("Fit all")
        fit.setToolTip("Zoom to the pad, the ground station and every vehicle")
        fit.clicked.connect(self.fit_all)
        pad = QPushButton("Pad")
        pad.clicked.connect(self._center_pad)
        clear = QPushButton("Clear trails")
        clear.clicked.connect(self.view.clear_trails)
        self.layer = QComboBox()
        self.layer.setToolTip("Offline map file (maps/*.mbtiles, see helios-maps)")
        self.layer.addItem("(no map)", "")
        for m in self.maps:
            self.layer.addItem(m.stem, m.name)
        self.layer.currentIndexChanged.connect(
            lambda _i: self.set_options({"layer": self.layer.currentData()}))
        bar = QHBoxLayout()
        for w in (self.follow, fit, pad, clear):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(QLabel("Map"))
        bar.addWidget(self.layer)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)
        self._store_name: str | None = None
        self._dirty = True
        self._last_paint = 0.0
        self._recycle_mode: str | None = None
        self.apply_options()

    def options(self) -> list[Opt]:
        names = [""] + [m.name for m in self.maps]
        default = next((m.name for m in self.maps if "imagery" in m.name and "topo" not in m.name),
                       names[1] if len(names) > 1 else "")
        return [
            Opt("layer", "Map file", default, "choice", names, tip="maps/*.mbtiles; empty = grid only"),
            Opt("follow", "Follow", "both", "choice", ["both", "sustainer", "booster", "off"]),
            Opt("dim", "Dim map (%)", 25, minimum=0, maximum=90, tip="Darken imagery so tracks stand out"),
            Opt("rings", "Range rings around the pad", True),
            Opt("ring_steps", "Ring distances (mi or km)", "1, 2, 5, 10, 20"),
            Opt("trails", "Show trails", True),
            Opt("trail_s", "Trail length (s, 0 = whole flight)", 0, minimum=0, maximum=36000),
            Opt("trackers", "Show tracker beams", True),
            Opt("landing", "Show landing estimates", True),
            Opt("labels", "Vehicle labels", True),
            Opt("event_markers", "Mark apogee/main/landing", True),
            Opt("icon_px", "Marker size (px)", 14, minimum=6, maximum=40),
            Opt("fps", "Max redraw rate (fps)", 15, minimum=1, maximum=60),
            Opt("clear_on_recycle", "Clear trails when the mission recycles", True),
        ]

    def apply_options(self) -> None:
        o, v = self.opts, self.view
        if o["layer"] != self._store_name:
            self._store_name = o["layer"]
            path = self.api.ui_settings.maps_dir / o["layer"] if o["layer"] else None
            self._swap_store(open_store(path))
            i = self.layer.findData(o["layer"])
            if i >= 0 and i != self.layer.currentIndex():
                self.layer.blockSignals(True)
                self.layer.setCurrentIndex(i)
                self.layer.blockSignals(False)
        v.units = self.api.ui_settings.units
        v.dim = o["dim"] / 100
        v.show_rings, v.show_trails = o["rings"], o["trails"]
        v.show_trackers, v.show_landing, v.show_labels = o["trackers"], o["landing"], o["labels"]
        v.trail_s, v.icon_px = float(o["trail_s"]), o["icon_px"]
        try:
            v.rings_km = [float(x) for x in str(o["ring_steps"]).replace(";", ",").split(",") if x.strip()]
        except ValueError:
            v.rings_km = [1, 2, 5, 10, 20]
        self._set_follow(o["follow"], from_options=True)
        v.update()

    def _swap_store(self, store: Any) -> None:
        v = self.view
        v.loader.stop()
        old = v.store
        from .mapview import TileLoader

        v.store = store
        v.cache.clear()
        v.missing.clear()
        v.loader = TileLoader(store)
        v.loader.loaded.connect(v._on_tile)
        zr = store.zoom_range() if store else None
        v.tile_zmin, v.tile_zmax = zr if zr else (0, 0)
        v.attribution = store.metadata().get("attribution", "") if store else ""
        if old is not None:
            old.close()

    def _set_follow(self, mode: str, from_options: bool = False) -> None:
        self.view.follow = mode
        self.opts["follow"] = mode
        i = self.follow.findData(mode)
        if i >= 0 and i != self.follow.currentIndex():
            self.follow.blockSignals(True)
            self.follow.setCurrentIndex(i)
            self.follow.blockSignals(False)
        self._dirty = True

    def fit_all(self) -> None:
        pts = [(t.last["lon"], t.last["lat"]) for t in self.view.tracks.values()
               if t.last and t.last.get("lat") is not None]
        for loc in (self.view.pad, self.view.station):
            if loc:
                pts.append((loc["lon"], loc["lat"]))
        self._set_follow("off")
        self.view.fit(pts)

    def _center_pad(self) -> None:
        if self.view.pad:
            self._set_follow("off")
            self.view.set_view(self.view.pad["lon"], self.view.pad["lat"], 14)

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        for m in msgs:
            cat, _, name = m.topic.partition(".")
            if cat == "vehicle":
                self.view.update_vehicle(name, m.data, vcolor(name), name.upper())
            elif cat == "tracker":
                st = dict(m.data)
                st["color"] = VEHICLE_COLORS.get(self.api.vehicle(name) or "", "#ffffff")
                self.view.trackers[name] = st
            elif cat == "event" and self.opts["event_markers"]:
                d = m.data
                if d["event"] in ("apogee", "main", "landing"):
                    tr = self.view.tracks.get(d["vehicle"])
                    if tr and tr.last and tr.last.get("lat") is not None:
                        self.view.markers.append((tr.last["lon"], tr.last["lat"],
                                                  f"{d['vehicle'][:3].upper()} {d['label']}",
                                                  vcolor(d["vehicle"])))
            elif cat == "mission":
                mode = m.data.get("mode")
                if (self.opts["clear_on_recycle"] and self._recycle_mode not in (None, "idle")
                        and mode == "idle"):
                    self.view.clear_trails()
                    self.view.markers.clear()
                self._recycle_mode = mode
        if msgs:
            self._dirty = True
        now = time.monotonic()
        if visible and self._dirty and now - self._last_paint >= 1.0 / self.opts["fps"]:
            self._last_paint = now
            self._dirty = False
            self.view.apply_follow()
            self.view.update()


# ==================================================================== ATTITUDE
class AttitudePanel(Panel):
    """Navball + 3D view per stage."""

    title = "Attitude"

    def __init__(self, api: Any):
        super().__init__(api)
        self.sub = api.subscribe("vehicle.*")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.cols: dict[str, dict[str, QWidget]] = {}
        for v in STAGES:
            head = QLabel(v.upper())
            head.setAlignment(Qt.AlignmentFlag.AlignCenter)
            head.setStyleSheet(f"color:{VEHICLE_COLORS.get(v)};font-weight:700;letter-spacing:2px")
            nav = NavballWidget(VEHICLE_COLORS.get(v, "#42a5f5"))
            r3 = Rocket3DWidget(v, VEHICLE_COLORS.get(v, "#42a5f5"))
            self.cols[v] = {"head": head, "nav": nav, "r3": r3}
        self.latest: dict[str, dict[str, Any]] = {}
        self._last = 0.0
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("hidden", "Hide stages", [], "set", list(STAGES)),
            Opt("navball", "Show navball", True),
            Opt("view3d", "Show 3D view", True),
            Opt("layout", "Arrange", "side by side", "choice", ["side by side", "stacked"]),
            Opt("camera", "3D camera", "world", "choice", ["world", "chase"]),
            Opt("navball_px", "Navball max resolution (px)", 320, minimum=80, maximum=800,
                tip="Rendering cost grows with the square of this"),
            Opt("readouts", "Pitch/heading/roll readouts", True),
            Opt("fps", "Max redraw rate (fps)", 30, minimum=1, maximum=60),
        ]

    def apply_options(self) -> None:
        o = self.opts
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().hide()
        side = o["layout"] == "side by side"
        for i, v in enumerate(s for s in STAGES if s not in o["hidden"]):
            w = self.cols[v]
            w["nav"].max_px = o["navball_px"]
            w["nav"].show_readouts = o["readouts"]
            w["r3"].camera = o["camera"]
            body = ([w["nav"]] if o["navball"] else []) + ([w["r3"]] if o["view3d"] else [])
            if side:  # one column per stage: title, navball, 3D
                self.grid.addWidget(w["head"], 0, i)
                for j, wd in enumerate(body):
                    self.grid.addWidget(wd, 1 + j, i)
            else:  # one row per stage: title above navball | 3D
                self.grid.addWidget(w["head"], 2 * i, 0, 1, 2)
                for j, wd in enumerate(body):
                    self.grid.addWidget(wd, 2 * i + 1, j)
            for wd in [w["head"], *body]:
                wd.show()
        # Navball gets the larger share; titles stay compact.
        for r in range(self.grid.rowCount()):
            self.grid.setRowStretch(r, 0)
        if side:
            self.grid.setRowStretch(1, 3 if o["navball"] else 2)
            self.grid.setRowStretch(2, 2)
        else:
            for i in range(len(STAGES)):
                self.grid.setRowStretch(2 * i + 1, 1)

    def tick(self, visible: bool) -> None:
        for m in self.sub.drain():
            self.latest[m.topic.partition(".")[2]] = m.data
        now = time.monotonic()
        if not visible or now - self._last < 1.0 / self.opts["fps"]:
            return
        self._last = now
        for v, st in self.latest.items():
            w = self.cols.get(v)
            if w is None or v in self.opts["hidden"]:
                continue
            att, vel = st.get("attitude"), velocity_enu(st)
            if self.opts["navball"]:
                w["nav"].set_state(att, vel)
            if self.opts["view3d"]:
                w["r3"].set_state(att, vel, st.get("alt_agl") or 0.0,
                                  burning=(st.get("accel") or 0) > 15 or st.get("phase") == "boost")


# ====================================================================== GAUGES
#: Value kinds: how to convert SI values for display.
KINDS = {
    "alt": ("ft|m", lambda v, u: U.alt_value(v, u)),
    "speed": ("mph|km/h", lambda v, u: U.speed_value(v, u)),
    "vspeed": ("ft/s|m/s", lambda v, u: v / U.FT if u == "imperial" else v),
    "dist": ("mi|km", lambda v, u: v / U.MI if u == "imperial" else v / 1000),
    "accel_g": ("g|g", lambda v, u: v / 9.80665),
    "mach": ("Mach|Mach", lambda v, u: v),
    "q_kpa": ("kPa|kPa", lambda v, u: v / 1000),
    "deg": ("°|°", lambda v, u: v),
    "raw": ("|", lambda v, u: v),
}


def default_gauges() -> list[dict[str, Any]]:
    """Ranges are in SI (m, m/s, m/s², Pa) so changing units never breaks a gauge."""
    g = []
    for v, alt_hi, spd_hi in (("sustainer", 27_500, 900), ("booster", 4_600, 450)):
        g += [
            {"vehicle": v, "field": "alt_agl", "label": "Altitude", "kind": "alt", "lo": 0, "hi": alt_hi},
            {"vehicle": v, "field": "speed", "label": "Speed", "kind": "speed", "lo": 0, "hi": spd_hi},
            {"vehicle": v, "field": "vvel", "label": "Vertical", "kind": "vspeed", "lo": -150, "hi": spd_hi},
            {"vehicle": v, "field": "accel", "label": "Accel", "kind": "accel_g", "lo": -50, "hi": 150,
             "warn": 120, "danger": 140},
            {"vehicle": v, "field": "mach", "label": "Mach", "kind": "mach", "lo": 0, "hi": 3,
             "decimals": 2},
            {"vehicle": v, "field": "attitude.tilt_deg", "label": "Tilt", "kind": "deg", "lo": 0, "hi": 180},
        ]
    return g


def field_value(st: dict[str, Any], path: str) -> Any:
    cur: Any = st
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


class GaugesPanel(Panel):
    """Configurable arc gauges for any fused vehicle field (or any telemetry field)."""

    title = "Gauges"

    def __init__(self, api: Any):
        super().__init__(api)
        cfg = (getattr(api.ui_settings, "panels", None) or {}).get("Gauges", {})
        self.specs: list[dict[str, Any]] = list(cfg.get("gauges") or default_gauges())
        self.sub = api.subscribe("vehicle.*", "telemetry.*")
        self.latest: dict[str, dict[str, Any]] = {}
        self.grid = QGridLayout()
        self.gauges: list[ArcGauge] = []
        edit = QPushButton("Edit gauges…")
        edit.clicked.connect(self.edit_dialog)
        reset = QPushButton("Reset peaks")
        reset.clicked.connect(lambda: [g.reset_peak() for g in self.gauges])
        bar = QHBoxLayout()
        bar.addWidget(edit)
        bar.addWidget(reset)
        bar.addStretch()
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addLayout(self.grid, 1)
        self._last = 0.0
        self.apply_options()

    def config_defaults(self) -> dict[str, Any]:
        d = super().config_defaults()
        d.pop("gauges", None)  # handled separately (a list, not an option)
        return d

    def options(self) -> list[Opt]:
        return [
            Opt("columns", "Columns (0 = fit to width)", 0, minimum=0, maximum=24),
            Opt("hidden", "Hide stages", [], "set", list(STAGES)),
            Opt("peaks", "Show peak markers", True),
            Opt("min_px", "Minimum gauge size (px)", 100, minimum=60, maximum=600),
            Opt("fps", "Max redraw rate (fps)", 20, minimum=1, maximum=60),
        ]

    def rebuild(self) -> None:
        for g in self.gauges:
            g.setParent(None)
            g.deleteLater()
        self.gauges = []
        units = self.api.ui_settings.units
        for spec in self.specs:
            unit_pair, conv = KINDS.get(spec.get("kind", "raw"), KINDS["raw"])
            unit = unit_pair.split("|")[0 if units == "imperial" else 1]
            v = spec.get("vehicle", "")
            g = ArcGauge(spec.get("label", spec["field"]), unit,
                         conv(spec.get("lo", 0), units), conv(spec.get("hi", 100), units),
                         VEHICLE_COLORS.get(v, "#80cbc4"), int(spec.get("decimals", 0)))
            g.warn = conv(spec["warn"], units) if spec.get("warn") is not None else None
            g.danger = conv(spec["danger"], units) if spec.get("danger") is not None else None
            g.subtitle = v.upper()
            g.spec, g.conv = spec, conv  # type: ignore[attr-defined]
            self.gauges.append(g)
        self.apply_options()

    def apply_options(self) -> None:
        if not self.gauges and self.specs:
            self.rebuild()
            return
        shown = [g for g in self.gauges if g.spec.get("vehicle") not in self.opts["hidden"]]  # type: ignore[attr-defined]
        for g in self.gauges:
            g.show_peak = self.opts["peaks"]
            # Small hard minimum so the grid can shrink and reflow; min_px is honoured
            # by the column choice instead (else the panel could never get narrower).
            g.setMinimumSize(56, 56)
        self._cols = self.columns()
        regrid(self.grid, shown, self._cols)
        for g in self.gauges:
            g.setVisible(g in shown)

    def columns(self) -> int:
        """Fixed column count, or the count that makes the gauges as big as the panel allows.

        Each candidate column count gives a cell of ``width / cols`` by
        ``height / rows``; the gauge is a circle, so its size is the smaller of
        the two. Ties go to layouts that keep each stage on its own rows.
        """
        if self.opts["columns"]:
            return int(self.opts["columns"])
        shown = [g for g in self.gauges if g.spec.get("vehicle") not in self.opts["hidden"]]  # type: ignore[attr-defined]
        n = len(shown)
        if n <= 1:
            return 1
        gap = 8
        w = max(1, self.width() - 12)
        top = self.grid.geometry().top() if self.grid.geometry().isValid() else 40
        h = max(1, self.height() - top - 8)
        per_stage = max(1, max(sum(1 for g in shown if g.spec.get("vehicle") == v)  # type: ignore[attr-defined]
                               for v in {g.spec.get("vehicle") for g in shown}))  # type: ignore[attr-defined]
        min_px = self.opts["min_px"]

        def score(c: int) -> tuple[float, int, int]:
            rows = math.ceil(n / c)
            side = min((w - gap * (c - 1)) / c, (h - gap * (rows - 1)) / rows)
            tidy = 1 if per_stage % c == 0 or c % per_stage == 0 else 0
            return (round(side / 12), tidy, -c)  # 12 px buckets so tidiness can break near-ties

        fit = max(1, (w + gap) // (min_px + gap))  # never squeeze below the minimum size
        return max(range(1, min(n, fit) + 1), key=score)

    def resizeEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(ev)
        if not self.opts["columns"] and self.gauges and self.columns() != getattr(self, "_cols", 0):
            self.apply_options()

    def on_units(self) -> None:
        self.rebuild()

    def save_state(self) -> dict[str, Any]:
        return {**super().save_state(), "gauges": self.specs}

    def restore_state(self, state: dict[str, Any]) -> None:
        if state.get("gauges"):
            self.specs = list(state["gauges"])
        super().restore_state(state)
        self.rebuild()

    def tick(self, visible: bool) -> None:
        for m in self.sub.drain():
            cat, _, name = m.topic.partition(".")
            if cat == "vehicle":
                self.latest[name] = m.data
            else:
                self.latest.setdefault(f"telemetry.{name}", {}).update(m.data)
        now = time.monotonic()
        if not visible or now - self._last < 1.0 / self.opts["fps"]:
            return
        self._last = now
        units = self.api.ui_settings.units
        for g in self.gauges:
            spec = g.spec  # type: ignore[attr-defined]
            src = spec.get("vehicle", "")
            st = self.latest.get(src) or self.latest.get(f"telemetry.{src}") or {}
            raw = field_value(st, spec["field"])
            g.set_value(None if not isinstance(raw, int | float) else g.conv(raw, units))  # type: ignore[attr-defined]

    def edit_dialog(self) -> None:
        dlg = GaugeEditor(self.specs, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.specs = dlg.specs()
            self.rebuild()


class GaugeEditor(QDialog):
    COLS = ["vehicle", "field", "label", "kind", "lo", "hi", "warn", "danger", "decimals"]

    def __init__(self, specs: list[dict[str, Any]], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit gauges (ranges in SI: m, m/s, m/s², Pa)")
        self.resize(900, 420)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for s in specs:
            self._add(s)
        add = QPushButton("Add")
        add.clicked.connect(lambda: self._add({"vehicle": "sustainer", "field": "alt_agl", "label": "New",
                                               "kind": "alt", "lo": 0, "hi": 1000}))
        rm = QPushButton("Remove selected")
        rm.clicked.connect(lambda: [self.table.removeRow(r) for r in sorted(
            {i.row() for i in self.table.selectedIndexes()}, reverse=True)])
        dflt = QPushButton("Defaults")
        dflt.clicked.connect(self._defaults)
        help_ = QLabel("vehicle: sustainer/booster or a plugin name for raw telemetry · field: alt_agl, "
                       "speed, vvel, accel, mach, q_pa, range_m, downrange_m, attitude.tilt_deg, "
                       "max_alt_agl, or any telemetry field · kind: " + ", ".join(KINDS))
        help_.setWordWrap(True)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        row = QHBoxLayout()
        for b in (add, rm, dflt):
            row.addWidget(b)
        row.addStretch()
        lay = QVBoxLayout(self)
        lay.addWidget(help_)
        lay.addWidget(self.table)
        lay.addLayout(row)
        lay.addWidget(btns)

    def _add(self, s: dict[str, Any]) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, k in enumerate(self.COLS):
            v = s.get(k)
            self.table.setItem(r, c, QTableWidgetItem("" if v is None else str(v)))

    def _defaults(self) -> None:
        self.table.setRowCount(0)
        for s in default_gauges():
            self._add(s)

    def specs(self) -> list[dict[str, Any]]:
        out = []
        for r in range(self.table.rowCount()):
            s: dict[str, Any] = {}
            for c, k in enumerate(self.COLS):
                txt = (self.table.item(r, c).text() if self.table.item(r, c) else "").strip()
                if not txt:
                    continue
                if k in ("lo", "hi", "warn", "danger"):
                    try:
                        s[k] = float(txt)
                    except ValueError:
                        continue
                elif k == "decimals":
                    s[k] = int(float(txt)) if txt.replace(".", "").isdigit() else 0
                else:
                    s[k] = txt
            if s.get("field"):
                s.setdefault("kind", "raw")
                out.append(s)
        return out


# ==================================================================== TIMELINE
def fmt_clock(t_plus: float | None, mode: str = "flight") -> str:
    if t_plus is None:
        return "T  --:--:--"
    sign = "+" if t_plus >= 0 else "−"
    # Counting down shows whole seconds remaining (T−1 until the instant of T-0).
    s = abs(t_plus) if t_plus >= 0 else math.ceil(-t_plus)
    return f"T{sign} {int(s // 3600):02d}:{int(s % 3600 // 60):02d}:{int(s % 60):02d}"


#: Which event gets the label when several share a spot on the timeline.
EVENT_PRIO = {"liftoff": 9, "apogee": 8, "separation": 7, "landing": 6, "main": 6, "ignition": 5,
              "drogue": 4, "burnout2": 3, "burnout": 3, "max_q": 2, "mach1": 2}
#: Log-scale knee (s): time within this of T-0 is spread out roughly linearly.
LOG_KNEE_S = 6.0


def slog(t: float, k: float = LOG_KNEE_S) -> float:
    """Symmetric log: linear near 0, logarithmic beyond ``k`` (keeps the first seconds readable)."""
    return math.copysign(math.log1p(abs(t) / k), t)


def nice_ticks(lo: float, hi: float, to_x: Any, min_px: float = 52.0) -> list[float]:
    """Tick times in [lo, hi], most round first, at least ``min_px`` apart on screen."""
    order = [0, 60, 120, 300, 600, 1800, 3600, 30, 10, 180, 240, 900, 1200, 2400, 5, 20, 45, 90,
             150, 420, 480, 1500, 2, 15, 1, 3, 4, 7, 8, 25, 40, 50, 75, 100]
    chosen: list[float] = []
    xs: list[float] = []
    for a in order:
        for t in ((a,) if a == 0 else (a, -a)):
            if lo <= t <= hi:
                x = to_x(t)
                if all(abs(x - o) >= min_px for o in xs):
                    chosen.append(float(t))
                    xs.append(x)
    return sorted(chosen)


def fmt_tick(t: float) -> str:
    if not t:
        return "T-0"
    a = abs(t)
    if a >= 60:
        body = f"{a / 60:.0f}m" if a % 60 == 0 else f"{a // 60:.0f}:{a % 60:02.0f}"
    else:
        body = f"{a:.0f}s"
    return f"T{'+' if t > 0 else '−'}{body}"


class TimelineWidget(QWidget):
    """Mission timeline: planned (hollow) vs actual (filled) events, one lane per stage.

    Readable when crowded: a log time scale (``scale="log"``) gives the busy
    first seconds room; dots closer than a few pixels form a cluster labelled
    with its most important event plus a count ("Liftoff +3"); labels are placed
    most important first into rows above and below the lane (leader lines for
    the outer rows) and never overlap. Hover a dot for every event under it.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumHeight(110)
        self.mission: dict[str, Any] = {}
        self.window = "full"  # full | follow
        self.scale = "log"  # log | linear
        self.follow_s = 120.0
        self.show_plan = True
        self._hits: list[tuple[float, float, str]] = []  # dot positions for tooltips
        self.labels_drawn = 0  # for tests
        self.label_rects: list[QRectF] = []
        self.setMouseTracking(True)

    def event(self, ev: Any) -> bool:
        if ev.type() == QEvent.Type.ToolTip:
            pos = ev.pos()
            near = [t for x, y, t in self._hits if abs(x - pos.x()) <= 9 and abs(y - pos.y()) <= 10]
            if near:
                QToolTip.showText(ev.globalPos(), "\n".join(near), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(ev)

    def x_range(self, now_t: float | None) -> tuple[float, float]:
        plan = self.mission.get("plan") or []
        evs = [e["t_plus"] for e in self.mission.get("events") or [] if e.get("t_plus") is not None]
        if self.window == "follow" and now_t is not None:
            return now_t - self.follow_s * 0.3, now_t + self.follow_s * 0.7
        ts = [p["t"] for p in plan] + evs + ([now_t] if now_t is not None else [])
        lo = min([-20.0] + ts)
        hi = max([60.0] + [t * 1.08 + 10 for t in ts])
        return lo, hi

    def _items(self, lanes: dict[str, float]) -> list[dict[str, Any]]:
        m = self.mission
        done = {(ev.get("vehicle"), ev.get("event")) for ev in m.get("events") or []}
        out = []
        for ev in m.get("events") or []:
            v, t = ev.get("vehicle"), ev.get("t_plus")
            if v in lanes and t is not None:
                label = ev.get("label") or ev["event"]
                out.append({"v": v, "t": t, "ev": ev["event"], "label": label, "done": True,
                            "tip": f"{v.upper()} {label}  T+{t:.1f} s"})
        if self.show_plan:
            for ev in m.get("plan") or []:
                for v in ([ev["vehicle"]] if ev.get("vehicle") else list(lanes)):
                    if v not in lanes or (v, ev["event"]) in done:
                        continue
                    label = ev.get("label") or ev["event"].replace("_", " ").title()
                    out.append({"v": v, "t": ev["t"], "ev": ev["event"], "label": label, "done": False,
                                "tip": f"{v.upper()} {label} (planned T+{ev['t']:.0f} s)"})
        return out

    def next_event(self, now_t: float | None) -> dict[str, Any] | None:
        """The next planned event still to come (for the "NEXT" readout)."""
        if now_t is None:
            return None
        lanes = {"sustainer": 0.0, "booster": 0.0}
        todo = [i for i in self._items(lanes) if not i["done"] and i["t"] > now_t]
        return min(todo, key=lambda i: i["t"]) if todo else None

    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        m = self.mission
        now_t = m.get("t_plus")
        if m.get("t0") is not None and m.get("mode") in ("flight", "countdown"):
            now_t = time.time() - m["t0"]
        lo, hi = self.x_range(now_t)
        left, right = 56.0, w - 18.0
        log = self.scale == "log" and self.window != "follow"
        f = slog if log else (lambda t: t)
        f_lo, f_hi = f(lo), f(hi)

        def X(t: float) -> float:
            return left + (f(t) - f_lo) / ((f_hi - f_lo) or 1) * (right - left)

        top = 16.0
        lanes = {"sustainer": top + (h - top) * 0.30, "booster": top + (h - top) * 0.76}
        mid = (lanes["sustainer"] + lanes["booster"]) / 2
        bands = {"sustainer": (top, mid), "booster": (mid, float(h))}
        small = QFont()
        small.setPointSize(8)
        label_font = QFont()
        label_font.setPointSize(9)
        bold = QFont(label_font)
        bold.setBold(True)
        # Time axis.
        p.setFont(small)
        for t in nice_ticks(lo, hi, X):
            x = X(t)
            p.setPen(QPen(theme.color("muted") if t == 0 else theme.color("faint"), 1))
            p.drawLine(QPointF(x, top), QPointF(x, h - 4))
            p.setPen(theme.color("muted"))
            p.drawText(QRectF(x - 34, 0, 68, 13), Qt.AlignmentFlag.AlignCenter, fmt_tick(t))
        for v, y in lanes.items():
            col = vcolor(v)
            p.setFont(bold)
            p.setPen(col)
            p.drawText(QRectF(2, y - 8, left - 8, 16),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, v[:3].upper())
            p.setPen(QPen(theme.color("track"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(left, y), QPointF(right, y))
            if now_t is not None:
                p.setPen(QPen(col, 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(max(left, X(lo)), y), QPointF(min(right, max(left, X(now_t))), y))
        # Dots, then clusters, then labels by priority.
        self._hits = []
        self.label_rects = []
        items = self._items(lanes)
        for it in items:
            it["x"] = X(it["t"])
        clusters: list[dict[str, Any]] = []
        for v in lanes:
            row = sorted((i for i in items if i["v"] == v), key=lambda i: i["x"])
            for it in row:
                c = clusters[-1] if clusters and clusters[-1]["v"] == v else None
                if c and it["x"] - c["items"][-1]["x"] < 11:
                    c["items"].append(it)
                else:
                    clusters.append({"v": v, "items": [it]})
        for it in sorted(items, key=lambda i: i["done"]):  # actual events on top
            x, y, v = it["x"], lanes[it["v"]], it["v"]
            self._hits.append((x, y, it["tip"]))
            if it["done"]:
                p.setPen(QPen(theme.color("text"), 1.5))
                p.setBrush(vcolor(v))
                p.drawEllipse(QPointF(x, y), 6, 6)
            else:
                p.setPen(QPen(vcolor(v), 2))
                p.setBrush(theme.color("panel"))
                p.drawEllipse(QPointF(x, y), 4.5, 4.5)
        for c in clusters:
            c["lead"] = max(c["items"], key=lambda i: (EVENT_PRIO.get(i["ev"], 1), i["done"], i["t"]))
            c["prio"] = EVENT_PRIO.get(c["lead"]["ev"], 1) + (0.5 if c["lead"]["done"] else 0)
        fm = {True: QFontMetricsF(bold), False: QFontMetricsF(label_font)}
        placed: list[QRectF] = []
        drawn = 0
        for c in sorted(clusters, key=lambda c: -c["prio"]):
            lead, v = c["lead"], c["v"]
            x, y = lead["x"], lanes[v]
            text = lead["label"] + (f"  +{len(c['items']) - 1}" if len(c["items"]) > 1 else "")
            met = fm[lead["done"]]
            tw, th = met.horizontalAdvance(text) + 6, met.height()
            rows = [9.0, -9.0 - th, 9.0 + th + 1, -10.0 - 2 * th, 10.0 + 2 * th + 1]
            band_lo, band_hi = bands[v]
            for i, dy in enumerate(rows):
                r = QRectF(x - tw / 2, y + dy, tw, th)
                r.moveLeft(max(2.0, min(r.left(), w - tw - 2)))
                if r.top() < band_lo or r.bottom() > band_hi:
                    continue  # stay inside this stage's lane
                if any(r.intersects(o) for o in placed):
                    continue
                placed.append(r)
                if i >= 2 or abs(r.center().x() - x) > 6:  # leader line to the dot
                    p.setPen(QPen(theme.color("faint"), 1))
                    yy = r.bottom() if dy < 0 else r.top()
                    p.drawLine(QPointF(x, y + (-6 if dy < 0 else 6)), QPointF(r.center().x(), yy))
                p.setFont(bold if lead["done"] else label_font)
                p.setPen(theme.color("text") if lead["done"] else theme.color("muted"))
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
                drawn += 1
                break
        self.labels_drawn = drawn
        self.label_rects = placed
        if now_t is not None and lo <= now_t <= hi:
            x = X(now_t)
            p.setPen(QPen(QColor("#ff5252"), 2))
            p.drawLine(QPointF(x, top), QPointF(x, h - 4))
        p.end()


class TimelinePanel(Panel):
    """Mission clock (countdown/hold/T-0), timeline and event table."""

    title = "Timeline"

    def __init__(self, api: Any):
        super().__init__(api)
        self.fs = flight_plugin(api)
        self.sub = api.subscribe("mission.*")
        self.clock = QLabel(fmt_clock(None))
        f = QFont("Menlo, Consolas, DejaVu Sans Mono, monospace")
        f.setPointSize(26)
        f.setBold(True)
        self.clock.setFont(f)
        self.mode = QLabel("NO T-0")
        self.mode.setStyleSheet("font-weight:700;letter-spacing:2px;color:#9aa5b1")
        self.secs = QSpinBox(minimum=5, maximum=24 * 3600, value=60, suffix=" s")
        btns = []
        for text, fn in (("Countdown", lambda: self._cmd("countdown", seconds=self.secs.value())),
                         ("Hold", lambda: self._cmd("hold")), ("Resume", lambda: self._cmd("resume")),
                         ("T-0 now", lambda: self._cmd("set_t0")), ("Recycle", lambda: self._cmd("recycle"))):
            b = QPushButton(text)
            b.setStyleSheet("padding:3px 8px")
            b.clicked.connect(fn)
            b.setEnabled(self.fs is not None)
            btns.append(b)
        if self.fs is None:
            self.mode.setText("no flight_state plugin configured")
        top = QHBoxLayout()
        top.addWidget(self.clock)
        top.addSpacing(12)
        top.addWidget(self.mode)
        self.next = QLabel("")
        self.next.setToolTip("Next planned event")
        self.next.setMinimumWidth(0)
        self.next.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addSpacing(16)
        top.addWidget(self.next)
        top.addStretch()
        top.addWidget(self.secs)
        for b in btns:
            top.addWidget(b)
        self.timeline = TimelineWidget()
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Stage", "Event", "Planned", "Actual", "Δ", "Altitude"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setMinimumHeight(60)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.timeline)
        self.split.addWidget(self.table)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        self.split.setChildrenCollapsible(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(2)
        lay.addLayout(top)
        lay.addWidget(self.split, 1)
        self.mission: dict[str, Any] = {}
        self._n_events = -1
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("window", "Time axis", "full", "choice", ["full", "follow"],
                tip="full: whole plan; follow: a moving window around now"),
            Opt("follow_s", "Follow window (s)", 120, minimum=10, maximum=3600),
            Opt("scale", "Time scale", "log", "choice", ["log", "linear"],
                tip="log: the first seconds after T-0 get more room (full axis only)"),
            Opt("plan", "Show planned events", True),
            Opt("table", "Show event table", True),
            Opt("clock_pt", "Clock size (pt)", 26, minimum=10, maximum=120),
        ]

    def apply_options(self) -> None:
        o = self.opts
        self.timeline.window, self.timeline.follow_s = o["window"], float(o["follow_s"])
        self.timeline.show_plan = o["plan"]
        self.timeline.scale = o["scale"]
        self.table.setVisible(o["table"])
        f = self.clock.font()
        f.setPointSize(o["clock_pt"])
        self.clock.setFont(f)

    def _cmd(self, cmd: str, **kw: Any) -> None:
        if self.fs:
            self.api.send(self.fs, cmd, **kw)

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        if msgs:
            self.mission = msgs[-1].data
            self.timeline.mission = self.mission
        if not visible:
            return
        m = self.mission
        mode = m.get("mode", "idle")
        t_plus = m.get("t_plus")
        if m.get("t0") is not None and mode in ("flight", "countdown"):
            t_plus = time.time() - m["t0"]
        self.clock.setText(fmt_clock(t_plus))
        colors = {"flight": theme.current().ok, "countdown": theme.current().warn,
                  "hold": theme.current().bad, "idle": theme.current().muted}
        self.mode.setText({"idle": "NO T-0", "hold": "HOLD"}.get(mode, mode.upper()))
        self.mode.setStyleSheet(f"font-weight:700;letter-spacing:2px;color:{colors.get(mode, '#fff')}")
        self.clock.setStyleSheet(f"color:{colors.get(mode, '#fff')}")
        self.timeline.update()
        nxt = self.timeline.next_event(t_plus) if mode == "flight" or mode == "countdown" else None
        self.next.setText("" if nxt is None else f"NEXT  {nxt['label']}  in {nxt['t'] - t_plus:.0f} s")
        self.next.setStyleSheet(f"font-weight:700;color:{theme.current().accent}")
        evs = m.get("events") or []
        if len(evs) != self._n_events:
            self._n_events = len(evs)
            self._fill_table(m)

    def _fill_table(self, m: dict[str, Any]) -> None:
        plan = {(p.get("vehicle"), p["event"]): p["t"] for p in m.get("plan") or []}
        rows = []
        for ev in m.get("events") or []:
            planned = plan.get((ev["vehicle"], ev["event"]), plan.get((None, ev["event"])))
            rows.append(ev | {"planned": planned})
        self.table.setRowCount(len(rows))
        units = self.api.ui_settings.units
        for r, ev in enumerate(rows):
            t, pl = ev.get("t_plus"), ev.get("planned")
            cells = [ev["vehicle"].upper(), ev.get("label", ev["event"]),
                     "" if pl is None else f"T+{pl:.1f}", "" if t is None else f"T+{t:.1f}",
                     "" if pl is None or t is None else f"{t - pl:+.1f} s", U.alt(ev.get("alt_agl"), units)]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 0:
                    item.setForeground(vcolor(ev["vehicle"]))
                self.table.setItem(r, c, item)
