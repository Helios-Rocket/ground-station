"""Qt panels. Each panel drains its own bus subscriptions in :meth:`Panel.tick`.

``tick(visible)`` is called by the main window's timer (~20 Hz) for *every*
panel so subscriptions never back up; panels skip expensive rendering when
not visible.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pyqtgraph as pg  # noqa: E402  (after PySide6 so pyqtgraph picks the binding)
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..api import StationAPI

#: Accent colours used everywhere a vehicle is shown.
VEHICLE_COLORS = {"sustainer": "#42a5f5", "booster": "#ffa726"}
STATE_COLORS = {"ok": "#2e7d32", "waiting": "#b7950b", "error": "#c62828",
                "starting": "#1565c0", "stopped": "#555555"}
MONO = QFont("Menlo, Consolas, DejaVu Sans Mono, monospace")
MONO.setStyleHint(QFont.StyleHint.Monospace)


def fmt_value(v: Any) -> str:
    """Compact display: 8 significant digits keeps lat/lon to ~1 m."""
    if isinstance(v, float):
        return f"{v:.8g}"
    if isinstance(v, list | tuple) and len(v) > 6:
        return f"[{len(v)} items]"
    return str(v)


class RingSeries:
    """Fixed-capacity (t, y) history with O(1) append and contiguous numpy views.

    Uses the "double buffer" trick: arrays are 2x capacity; when the end is
    reached the newest ``capacity`` points are copied to the front. Views
    handed to pyqtgraph are therefore always contiguous, with no per-frame copy.
    """

    def __init__(self, capacity: int):
        self.cap = capacity
        self.t = np.empty(2 * capacity)
        self.y = np.empty(2 * capacity)
        self.start = 0
        self.end = 0
        self.dirty = False

    def append(self, t: float, y: float) -> None:
        if self.end == 2 * self.cap:
            keep = self.end - self.start
            self.t[:keep] = self.t[self.start:self.end]
            self.y[:keep] = self.y[self.start:self.end]
            self.start, self.end = 0, keep
        self.t[self.end] = t
        self.y[self.end] = y
        self.end += 1
        if self.end - self.start > self.cap:
            self.start += 1
        self.dirty = True

    def __len__(self) -> int:
        return self.end - self.start

    def view(self) -> tuple[np.ndarray, np.ndarray]:
        return self.t[self.start:self.end], self.y[self.start:self.end]


class Panel(QWidget):
    title = "Panel"

    def __init__(self, api: StationAPI):
        super().__init__()
        self.api = api

    def tick(self, visible: bool) -> None:  # pragma: no cover - overridden
        pass


# ------------------------------------------------------------------- telemetry
class TelemetryPanel(Panel):
    """Latest value of every field per source + altitude/velocity plots."""

    title = "Telemetry"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("telemetry.*", "position.*")
        self.latest: dict[str, dict[str, Any]] = {}
        self.dirty: set[str] = set()
        self.items: dict[str, QTreeWidgetItem] = {}
        self.children: dict[str, dict[str, QTreeWidgetItem]] = {}
        self.t0 = time.time()
        self.series: dict[tuple[str, str], RingSeries] = {}
        ui = api.ui_settings
        self.plot_period = 1.0 / ui.plot_hz
        self.plot_points = ui.plot_points
        self.curves: dict[tuple[str, str], Any] = {}
        self._last_plot = 0.0

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Field", "Value"])
        self.tree.setFont(MONO)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)

        pg.setConfigOptions(antialias=False)
        self.plots = pg.GraphicsLayoutWidget()
        self.p_alt = self.plots.addPlot(row=0, col=0, title="Altitude (m)")
        self.p_vel = self.plots.addPlot(row=1, col=0, title="Vertical speed (m/s)")
        for p in (self.p_alt, self.p_vel):
            p.showGrid(x=True, y=True, alpha=0.3)
            # Only draw what's on screen, decimated to the pixel width: keeps
            # 30 Hz redraws cheap even with long histories at high data rates.
            p.setClipToView(True)
            p.setDownsampling(auto=True, mode="peak")
            p.addLegend(offset=(5, 5))
            p.setLabel("bottom", "t (s)")
        self.p_vel.setXLink(self.p_alt)

        split = QSplitter()
        split.addWidget(self.tree)
        split.addWidget(self.plots)
        split.setSizes([420, 800])
        lay = QVBoxLayout(self)
        lay.addWidget(split)

    def _add_point(self, plot: Any, key: tuple[str, str], t: float, v: Any) -> None:
        if v is None:
            return
        s = self.series.get(key)
        if s is None:
            s = self.series[key] = RingSeries(self.plot_points)
            # Same colour order per series; booster dashed, sustainer solid.
            pen = pg.mkPen(pg.intColor(len(self.curves), hues=9), width=2,
                           style=Qt.PenStyle.DashLine if self.api.vehicle(key[0]) == "booster"
                           else Qt.PenStyle.SolidLine)
            self.curves[key] = plot.plot(name=f"{self.api.label(key[0])} {key[1]}", pen=pen)
        s.append(t, float(v))

    def tick(self, visible: bool) -> None:
        for m in self.sub.drain():
            cat, _, src = m.topic.partition(".")
            key = f"{cat}.{src}"
            d = m.data
            if cat == "telemetry":
                # Merge packet types so e.g. AltOS location + sensor packets coexist.
                self.latest.setdefault(key, {}).update(d)
            else:
                self.latest[key] = d
            self.dirty.add(key)
            t = m.t_wall - self.t0
            # Plot conventions: telemetry height_m = barometric/Kalman AGL,
            # position alt_m = GPS MSL. Ground-station GPS (".gs") is not plotted.
            if cat == "position":
                if not src.endswith(".gs"):
                    self._add_point(self.p_alt, (src, "GPS MSL"), t, d.get("alt_m"))
                    self._add_point(self.p_vel, (src, "GPS"), t, d.get("vvel_mps"))
            else:
                self._add_point(self.p_alt, (src, "AGL"), t, d.get("height_m"))
                self._add_point(self.p_vel, (src, ""), t, d.get("speed_mps"))
        if not visible:
            return
        for key in sorted(self.dirty):
            item = self.items.get(key)
            if item is None:
                cat, _, src = key.partition(".")
                veh = self.api.vehicle(src)
                item = self.items[key] = QTreeWidgetItem(
                    self.tree, [f"{veh.upper() + ' · ' if veh and veh != 'ground' else ''}{key}", ""])
                if veh in VEHICLE_COLORS:
                    item.setForeground(0, QColor(VEHICLE_COLORS[veh]))
                item.setExpanded(True)
            children = self.children.setdefault(key, {})
            for k, v in self.latest[key].items():
                text = fmt_value(v)
                child = children.get(k)
                if child is None:
                    child = children[k] = QTreeWidgetItem(item, [k, text])
                elif child.text(1) != text:
                    child.setText(1, text)
        self.dirty.clear()
        now = time.monotonic()
        if now - self._last_plot >= self.plot_period:
            self._last_plot = now
            for key, s in self.series.items():
                if s.dirty:
                    s.dirty = False
                    x, y = s.view()
                    self.curves[key].setData(x, y, skipFiniteCheck=True)


# --------------------------------------------------------------------- trackers
class TrackerWidget(QGroupBox):
    def __init__(self, api: StationAPI, name: str):
        veh = api.vehicle(name)
        super().__init__(f"{name}  →  tracks {veh.upper()}" if veh in VEHICLE_COLORS else name)
        if veh in VEHICLE_COLORS:
            self.setStyleSheet(f"QGroupBox{{border:2px solid {VEHICLE_COLORS[veh]};"
                               "border-radius:6px;margin-top:14px;padding-top:6px}"
                               "QGroupBox::title{subcontrol-origin:margin;left:8px}")
        self.api, self.name = api, name
        big = QFont()
        big.setPointSize(22)
        big.setBold(True)
        self.az = QLabel("az —")
        self.el = QLabel("el —")
        for lbl in (self.az, self.el):
            lbl.setFont(big)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.solution = QLabel("auto-aim: —")
        self.mode = QPushButton("AUTO")
        self.mode.setCheckable(True)
        self.mode.setToolTip("Auto: follow rocket GPS. Any manual Point switches to manual.")
        self.mode.clicked.connect(self._toggle_mode)

        btns = QHBoxLayout()
        for label, cmd in (("Enable", "enable"), ("Disable", "disable"), ("Home", "home"),
                           ("Reset", "reset"), ("Status", "status")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, c=cmd: self._send(c))
            btns.addWidget(b)

        self.az_in = QDoubleSpinBox(minimum=-360, maximum=720, decimals=2, singleStep=1.0)
        self.el_in = QDoubleSpinBox(minimum=-10, maximum=90, decimals=2, singleStep=1.0)
        point = QPushButton("Point")
        point.clicked.connect(lambda: self._send("point", az=self.az_in.value(),
                                                 el=self.el_in.value()))
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Az°"))
        prow.addWidget(self.az_in)
        prow.addWidget(QLabel("El°"))
        prow.addWidget(self.el_in)
        prow.addWidget(point)
        prow.addWidget(self.mode)

        top = QHBoxLayout()
        top.addWidget(self.az)
        top.addWidget(self.el)
        top.addStretch()
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(btns)
        lay.addLayout(prow)
        lay.addWidget(self.solution)
        lay.addWidget(self.info)
        self.err = ""

    def _send(self, cmd: str, **kw: Any) -> None:
        try:
            self.api.send(self.name, cmd, **kw)
        except Exception as e:  # noqa: BLE001
            self.info.setText(f"error: {e}")

    def _toggle_mode(self) -> None:
        self._send("set_mode", mode="auto" if self.mode.isChecked() else "manual")

    def update_state(self, s: dict[str, Any]) -> None:
        if s.get("az") is not None:
            self.az.setText(f"az {s['az']:7.2f}°")
            self.el.setText(f"el {s['el']:6.2f}°")
        auto = s.get("mode") == "auto"
        self.mode.setChecked(auto)
        self.mode.setText("AUTO" if auto else "MANUAL")
        self.mode.setStyleSheet("background:#2e7d32;color:white" if auto else "")
        loc = s.get("location")
        loc_s = f"{loc['lat']:.5f}, {loc['lon']:.5f}, {loc['alt_m']:.0f} m" if loc else "NOT SET"
        self.info.setText(
            f"device: {s.get('device_state')}   connected: {s.get('connected')}   "
            f"target: {s.get('target')}\nlocation: {loc_s}\n"
            f"last ack: {s.get('last_ack')}   last error: {s.get('last_error')}")

    def update_solution(self, sol: dict[str, Any] | None, source: str) -> None:
        if sol:
            self.solution.setText(f"auto-aim ({source}): az {sol['az']:.2f}°  el {sol['el']:.2f}°"
                                  f"  range {sol['range_m'] / 1000:.2f} km")


class TrackerPanel(Panel):
    title = "Trackers"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("tracker.*", "autoaim.*")
        lay = QGridLayout(self)
        self.widgets: dict[str, TrackerWidget] = {}
        names = api.plugin_names("tracker")
        for i, n in enumerate(names):
            w = self.widgets[n] = TrackerWidget(api, n)
            lay.addWidget(w, i // 2, i % 2)
        if not names:
            lay.addWidget(QLabel("No tracker plugins configured."))
        lay.setRowStretch(len(names) // 2 + 1, 1)

    def tick(self, visible: bool) -> None:
        latest: dict[str, Any] = {}
        aims: dict[str, Any] = {}  # one per auto-aim instance (one per vehicle)
        for m in self.sub.drain():
            if m.topic.startswith("tracker."):
                latest[m.topic[8:]] = m.data
            else:
                aims[m.topic] = m.data
        for n, s in latest.items():
            if n in self.widgets:
                self.widgets[n].update_state(s)
        for aim in aims.values():
            for n, sol in aim["solutions"].items():
                if n in self.widgets:
                    self.widgets[n].update_solution(sol, aim["source"])


# ------------------------------------------------------------- diversity radios
class DiversityWidget(QGroupBox):
    """One Teensy dual-E32 diversity receiver: link quality per radio + selection."""

    def __init__(self, api: StationAPI, name: str):
        super().__init__(f"{api.label(name)}  (E32 diversity receiver)")
        self.api, self.name = api, name
        big = QFont()
        big.setPointSize(16)
        big.setBold(True)
        self.head = QLabel("waiting for status…")
        self.head.setFont(big)
        grid = QGridLayout()
        self.bars: dict[str, QProgressBar] = {}
        self.stats: dict[str, QLabel] = {}
        for i, r in enumerate(("A", "B")):
            bar = QProgressBar(maximum=1000, textVisible=True)
            bar.setFormat(f"Radio {r}: —")
            self.bars[r], self.stats[r] = bar, QLabel("")
            grid.addWidget(bar, i, 0)
            grid.addWidget(self.stats[r], i, 1)
        btns = QHBoxLayout()
        for label, cmd in (("Force A", "select_a"), ("Force B", "select_b"), ("AUTO", "auto"),
                           ("Status", "status"), ("Reset stats", "reset"), ("Show CFG", "config")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, c=cmd: self._send(c))
            btns.addWidget(b)
        self.msgs = QLabel("")
        self.msgs.setWordWrap(True)
        self.msgs.setFont(MONO)
        lay = QVBoxLayout(self)
        lay.addWidget(self.head)
        lay.addLayout(grid)
        lay.addLayout(btns)
        lay.addWidget(self.msgs)

    def _send(self, cmd: str) -> None:
        try:
            self.api.send(self.name, cmd)
        except Exception as e:  # noqa: BLE001
            self.msgs.setText(f"error: {e}")

    def update_status(self, p: dict[str, Any]) -> None:
        self.head.setText(f"mode {p['mode']}   selected radio {p['selected']}")
        for r, bar in self.bars.items():
            d = p.get(f"radio_{r.lower()}") or {}
            q = d.get("quality_pct")
            sel = " ◀ selected" if p["selected"] == r else ""
            bad = "  CONFIG FAILED" if d.get("cfg_error") else ""
            bar.setValue(int((q or 0) * 10))
            bar.setFormat(f"Radio {r}: {q if q is not None else '—'}%{sel}{bad}")
            color = "#c62828" if bad or (q or 0) < 50 else "#b7950b" if q < 90 else "#2e7d32"
            bar.setStyleSheet(f"QProgressBar::chunk{{background:{color}}}")
            self.stats[r].setText(f"rx {d.get('rx', '—')}  miss {d.get('miss', '—')}  "
                                  f"last {d.get('last', '—')}")

    def add_message(self, text: str) -> None:
        lines = (self.msgs.text().splitlines() + [text])[-6:]
        self.msgs.setText("\n".join(lines))


class RadiosPanel(Panel):
    title = "Radios"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        names = api.plugin_names("e32_diversity")
        self.sub = api.subscribe(*(f"telemetry.{n}" for n in names)) if names else None
        lay = QVBoxLayout(self)
        self.widgets = {n: DiversityWidget(api, n) for n in names}
        for w in self.widgets.values():
            lay.addWidget(w)
        if not names:
            lay.addWidget(QLabel("No diversity receivers configured."))
        lay.addStretch()

    def tick(self, visible: bool) -> None:
        if self.sub is None:
            return
        for m in self.sub.drain():
            w = self.widgets.get(m.topic.split(".", 1)[1])
            if w is None:
                continue
            if m.data.get("type") == "status":
                w.update_status(m.data)
            elif m.data.get("type") == "message":
                w.add_message(m.data["text"])


# ------------------------------------------------------------------------ video
class VideoPanel(Panel):
    title = "Video"
    FPS = 15

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.names = api.plugin_names("video")
        lay = QGridLayout(self)
        self.labels: dict[str, QLabel] = {}
        for i, n in enumerate(self.names):
            box = QGroupBox(api.label(n))
            v = QVBoxLayout(box)
            lbl = QLabel("no frame")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setMinimumSize(320, 180)
            lbl.setStyleSheet("background:#000;color:#888")
            v.addWidget(lbl)
            self.labels[n] = lbl
            lay.addWidget(box, i // 2, i % 2)
        if not self.names:
            lay.addWidget(QLabel("No video plugins configured."))
        self._last = 0.0
        self._ids: dict[str, int] = {}

    def tick(self, visible: bool) -> None:
        now = time.monotonic()
        if not visible or now - self._last < 1 / self.FPS:
            return
        self._last = now
        for n, lbl in self.labels.items():
            f = self.api.latest_frame(n)
            if f is None or id(f) == self._ids.get(n):
                continue
            self._ids[n] = id(f)
            h, w = f.shape[:2]
            img = QImage(f.data, w, h, f.strides[0], QImage.Format.Format_BGR888)
            lbl.setPixmap(QPixmap.fromImage(img).scaled(
                lbl.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation))


# ----------------------------------------------------------------------- stream
class StreamPanel(Panel):
    title = "Stream"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("stream.*")
        self.obs = api.plugin_names("obs")
        lay = QVBoxLayout(self)
        self.status = QLabel("OBS: not configured" if not self.obs else "OBS: connecting…")
        f = QFont()
        f.setPointSize(16)
        self.status.setFont(f)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        for label, cmd in (("Setup scene", "setup_scene"), ("Start stream", "start_stream"),
                           ("Stop stream", "stop_stream"), ("Start record", "start_record"),
                           ("Stop record", "stop_record")):
            b = QPushButton(label)
            b.setEnabled(bool(self.obs))
            b.clicked.connect(lambda _=False, c=cmd: self._send(c))
            row.addWidget(b)
        lay.addLayout(row)
        url = api.overlay_url()
        if url:
            r2 = QHBoxLayout()
            r2.addWidget(QLabel(f"Overlay: {url}"))
            ob = QPushButton("Open in browser")
            ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(url)))
            r2.addWidget(ob)
            r2.addStretch()
            lay.addLayout(r2)
            for v in api.plugin_names("video"):
                lay.addWidget(QLabel(f"Video {v}: {url}video/{v}.mjpg"))
        self.msg = QLabel("")
        lay.addWidget(self.msg)
        lay.addStretch()

    def _send(self, cmd: str) -> None:
        try:
            self.api.send(self.obs[0], cmd)
            self.msg.setText(f"sent {cmd}")
        except Exception as e:  # noqa: BLE001
            self.msg.setText(f"error: {e}")

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        if not msgs:
            return
        s = msgs[-1].data
        if not s.get("connected"):
            self.status.setText("OBS: not connected")
            return
        live = "🔴 LIVE " + s.get("stream_timecode", "") if s.get("streaming") else "not streaming"
        rec = "⏺ REC " + s.get("record_timecode", "") if s.get("recording") else "not recording"
        self.status.setText(f"OBS: {live}   |   {rec}")


# ----------------------------------------------------------------------- health
class HealthPanel(Panel):
    """Pre-flight verification: every plugin's state, data age and counters."""

    title = "Health / Preflight"
    COLS = ["Plugin", "Vehicle", "Type", "State", "Data age", "Detail", "Counters"]
    STATE_COL = 3

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.banner = QLabel()
        f = QFont()
        f.setPointSize(20)
        f.setBold(True)
        self.banner.setFont(f)
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.bus = QLabel()
        lay = QVBoxLayout(self)
        lay.addWidget(self.banner)
        lay.addWidget(self.table)
        lay.addWidget(self.bus)
        self._last = 0.0
        self.go = False

    def tick(self, visible: bool) -> None:
        now = time.monotonic()
        if now - self._last < 0.5:
            return
        self._last = now
        snap = self.api.snapshot()
        bad = [n for n, s in snap.items() if s["state"] != "ok"]
        self.go = not bad
        self.banner.setText("GO: all systems nominal" if self.go else
                            f"NO-GO: {', '.join(self.api.label(b) for b in bad)}")
        self.banner.setStyleSheet(f"background:{'#2e7d32' if self.go else '#8e1b1b'};"
                                  "color:white;padding:8px;border-radius:6px")
        if not visible:
            return
        self.table.setRowCount(len(snap))
        order = {"sustainer": 0, "booster": 1, "ground": 2}
        rows = sorted(snap.items(), key=lambda kv: order.get(kv[1].get("vehicle") or "", 3))
        for r, (name, s) in enumerate(rows):
            age = s["data_age"]
            veh = s.get("vehicle") or ""
            cells = [name, veh.upper(), s["type"], s["state"].upper(),
                     "—" if age is None else f"{age:.1f}s", s["detail"],
                     "  ".join(f"{k}={v:g}" for k, v in sorted(s["counters"].items()))]
            for c, text in enumerate(cells):
                item = self.table.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(r, c, item)
                item.setText(text)
            self.table.item(r, self.STATE_COL).setBackground(
                QColor(STATE_COLORS.get(s["state"], "#555")))
            vcol = VEHICLE_COLORS.get(veh)
            self.table.item(r, 1).setForeground(QColor(vcol) if vcol else QColor("#ccc"))
        b = self.api.bus_stats()
        self.bus.setText(f"bus: {b['published']:,} messages, {b['dropped']:,} dropped by slow "
                         f"consumers, {b['subscriptions']} subscriptions   |   session: "
                         f"{self.api.session_dir}")


# ------------------------------------------------------------------------ debug
class DebugPanel(Panel):
    """Raw frame console + log, with filtering and a raw command line."""

    title = "Debug"
    MAX_LINES_PER_TICK = 400

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("frame.*", "log", maxsize=50_000)
        self.src = QComboBox()
        self.src.addItems(["All", "Log only"] + api.plugin_names())
        self.filter = QLineEdit(placeholderText="filter text…")
        self.pause = QCheckBox("Pause")
        # Checkable button: when off, new lines still arrive but the view stays put.
        self.autoscroll = QPushButton("Auto-scroll: ON")
        self.autoscroll.setCheckable(True)
        self.autoscroll.setChecked(True)
        self.autoscroll.setToolTip("Keep the newest line in view. Turn off to read back "
                                   "through history while data keeps arriving.")
        self.autoscroll.toggled.connect(self._autoscroll_toggled)
        clear = QPushButton("Clear")
        top = QHBoxLayout()
        top.addWidget(QLabel("Source"))
        top.addWidget(self.src)
        top.addWidget(self.filter, 1)
        top.addWidget(self.pause)
        top.addWidget(self.autoscroll)
        top.addWidget(clear)

        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(MONO)
        self.text.setMaximumBlockCount(5000)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        clear.clicked.connect(self.text.clear)

        self.target = QComboBox()
        self.target.addItems([n for n in api.plugin_names() if api.accepts_raw(n)])
        self.eol = QComboBox()
        self.eol.addItems(["\\n", "\\r\\n", "none"])
        self.cmd = QLineEdit(placeholderText="raw command to send…")
        self.cmd.returnPressed.connect(self._send)
        send = QPushButton("Send")
        send.clicked.connect(self._send)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Send to"))
        bottom.addWidget(self.target)
        bottom.addWidget(self.cmd, 1)
        bottom.addWidget(self.eol)
        bottom.addWidget(send)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.text)
        lay.addLayout(bottom)

    def _send(self) -> None:
        if not self.target.currentText():
            return
        eol = {"\\n": "\n", "\\r\\n": "\r\n", "none": ""}[self.eol.currentText()]
        try:
            self.api.send(self.target.currentText(), "raw", text=self.cmd.text() + eol)
            self.cmd.clear()
        except Exception as e:  # noqa: BLE001
            self._append(f"!! send failed: {e}")

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        if self.pause.isChecked() or not msgs:
            return
        src = self.src.currentText()
        flt = self.filter.text()
        lines = []
        for m in msgs:
            if m.topic == "log":
                if src not in ("All", "Log only"):
                    continue
                d = m.data
                line = f"[{d['level']}] {d['name']}: {d['msg']}"
            else:
                if src == "Log only" or (src != "All" and m.source != src):
                    continue
                line = f"{m.source:>12} | {m.data}"
            if flt and flt not in line:
                continue
            lines.append(time.strftime("%H:%M:%S", time.localtime(m.t_wall)) + " " + line)
        if len(lines) > self.MAX_LINES_PER_TICK:
            skipped = len(lines) - self.MAX_LINES_PER_TICK
            lines = [f"… {skipped} lines not shown (rate too high; use filter) …"] + \
                lines[-self.MAX_LINES_PER_TICK:]
        if lines:
            self._append("\n".join(lines))

    def _autoscroll_toggled(self, on: bool) -> None:
        self.autoscroll.setText(f"Auto-scroll: {'ON' if on else 'OFF'}")
        if on:
            sb = self.text.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _append(self, text: str) -> None:
        """Append, following the newest line only when auto-scroll is on."""
        sb = self.text.verticalScrollBar()
        if self.autoscroll.isChecked():
            self.text.appendPlainText(text)
            sb.setValue(sb.maximum())
            return
        # Keep the reader's place. When the 5000-line buffer is full, old lines
        # are trimmed from the top; shift by the number removed so the text
        # under the reader does not move.
        before_blocks = self.text.blockCount()
        pos = sb.value()
        self.text.appendPlainText(text)
        added = text.count("\n") + 1
        trimmed = max(0, before_blocks + added - self.text.blockCount())
        sb.setValue(max(0, pos - trimmed))
