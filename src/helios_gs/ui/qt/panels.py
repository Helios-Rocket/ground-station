"""Qt panels. Each panel drains its own bus subscriptions in :meth:`Panel.tick`.

``tick(visible)`` is called by the main window's timer (~20 Hz) for *every*
panel so subscriptions never back up; panels skip expensive rendering when
not visible.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from typing import Any

import numpy as np
import pyqtgraph as pg  # noqa: E402  (after PySide6 so pyqtgraph picks the binding)
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..api import StationAPI
from .options import Opt, resolve_options
from .tracker_view import NudgePad, PointingView

log = logging.getLogger(__name__)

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


class TimedPlots(pg.GraphicsLayoutWidget):
    """Plot area that measures how long it takes to paint (smoothed, in seconds)."""

    paint_s = 0.0

    def paintEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        t0 = time.perf_counter()
        super().paintEvent(ev)
        dt = time.perf_counter() - t0
        # Rise fast, decay slowly: back off at once, recover gently.
        self.paint_s = dt if dt > self.paint_s else 0.9 * self.paint_s + 0.1 * dt


#: Plots may use at most this share of the UI thread; above it they redraw less
#: often so clicks, menus and other panels stay responsive.
PLOT_BUDGET = 0.35
#: Points drawn per pixel of plot width (pyqtgraph's default is 5, x2 for
#: "peak" min/max pairs). 1 looks identical with peak downsampling and draws
#: 2.5-3x faster; it is lowered further, automatically, if painting is slow.
DS_FACTOR_MAX, DS_FACTOR_MIN = 1.0, 0.125
#: A single paint slower than this is a visible hitch: reduce detail.
SLOW_PAINT_S, FAST_PAINT_S = 0.050, 0.012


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

    def clear(self) -> None:
        self.start = self.end = 0
        self.dirty = True

    def view(self) -> tuple[np.ndarray, np.ndarray]:
        return self.t[self.start:self.end], self.y[self.start:self.end]


class Panel(QWidget):
    """Base panel.

    Customisation: list settings in :meth:`options` and read them from
    ``self.opts`` in :meth:`apply_options`. Defaults come from the ``Opt``
    list, then ``ui_settings.panels`` in the config, then the user's saved
    setup. Anything else worth keeping (e.g. graph choices) goes through
    :meth:`save_state`/:meth:`restore_state`.
    """

    title = "Panel"

    def __init__(self, api: StationAPI):
        super().__init__()
        self.api = api
        self.option_errors: list[str] = []
        self.opts: dict[str, Any] = resolve_options(self.options(), self.config_defaults(),
                                                    errors=self.option_errors)
        if self.option_errors:
            log.warning("%s: config ui_settings.panels: %s", self.title, "; ".join(self.option_errors))

    def options(self) -> list[Opt]:
        return []

    def config_defaults(self) -> dict[str, Any]:
        panels = getattr(self.api.ui_settings, "panels", None) or {}
        return {**panels.get(self.title, {}), **panels.get(type(self).__name__, {})}

    def default_options(self) -> dict[str, Any]:
        """Built-in defaults with the config's overrides applied."""
        return resolve_options(self.options(), self.config_defaults())

    def set_options(self, values: dict[str, Any]) -> None:
        self.opts = resolve_options(self.options(), self.opts, values)
        self.apply_options()

    def apply_options(self) -> None:
        """Make the widgets reflect ``self.opts``. Called after every change."""

    def tick(self, visible: bool) -> None:  # pragma: no cover - overridden
        pass

    def on_theme(self) -> None:
        """The colour theme changed (custom-painted widgets repaint on their own)."""

    def on_units(self) -> None:
        """Display units changed; panels that cache unit-dependent widgets rebuild."""

    def save_state(self) -> dict[str, Any]:
        """JSON-able settings to keep across restarts and in saved setups.

        Only options the user changed are stored, so improved defaults (and the
        config's ``ui_settings.panels``) still reach everyone else."""
        defaults = self.default_options()
        return {"options": {k: v for k, v in self.opts.items() if v != defaults.get(k)}}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Apply what :meth:`save_state` returned (possibly from an older version)."""
        self.opts = resolve_options(self.options(), self.config_defaults(), state.get("options"))
        self.apply_options()


def regrid(grid: QGridLayout, widgets: list[QWidget], columns: int) -> None:
    """Lay ``widgets`` out in ``columns`` columns (re-callable when options change).

    Rows holding something that can use more height (a gauge, a drawing) share the spare
    height; otherwise it goes below the last row, so fixed-size content stays at the top.
    """
    while grid.count():
        item = grid.takeAt(0)
        if item.widget() is not None and item.widget() not in widgets:
            item.widget().hide()
    for r in range(grid.rowCount()):
        grid.setRowStretch(r, 0)
    columns = max(1, columns)
    rows = math.ceil(len(widgets) / columns) if widgets else 0
    grows = [False] * rows
    for i, w in enumerate(widgets):
        grid.addWidget(w, i // columns, i % columns)
        w.show()
        grows[i // columns] |= _grows_vertically(w)
    for r, g in enumerate(grows):
        grid.setRowStretch(r, 1 if g else 0)
    grid.setRowStretch(rows, 0 if any(grows) else 1)


def _grows_vertically(w: QWidget) -> bool:
    if w.sizePolicy().verticalPolicy() in (QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding):
        return True
    lay = w.layout()
    return lay is not None and bool(lay.expandingDirections() & Qt.Orientation.Vertical)


# ------------------------------------------------------------------- telemetry
@dataclass
class GraphSpec:
    """One graph: which ``(topic key, field)`` series it shows.

    ``include`` holds ``"<topic key>:<field>"`` patterns (fnmatch, e.g.
    ``"telemetry.*:height_m"``) so graphs pick up sources as they appear;
    ``exclude`` holds exact series the user switched off. Wildcard source
    patterns skip ground-station positions (``position.<src>.gs``).
    """

    title: str
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)

    def matches(self, key: str, fld: str) -> bool:
        if f"{key}:{fld}" in self.exclude:
            return False
        for pat in self.include:
            kp, _, fp = pat.partition(":")
            if key.endswith(".gs") and "*" in kp and not kp.endswith(".gs"):
                continue
            if fnmatchcase(key, kp) and fnmatchcase(fld, fp):
                return True
        return False

    def set(self, key: str, fld: str, on: bool) -> None:
        exact = f"{key}:{fld}"
        if on:
            if exact in self.exclude:
                self.exclude.remove(exact)
            if not self.matches(key, fld):
                self.include.append(exact)
        else:
            if exact in self.include:
                self.include.remove(exact)
            if self.matches(key, fld):
                self.exclude.append(exact)


def default_graphs() -> list[GraphSpec]:
    """Telemetry ``height_m`` is barometric/Kalman AGL; position ``alt_m`` is GPS MSL."""
    return [GraphSpec("Altitude (m)", ["position.*:alt_m", "telemetry.*:height_m"]),
            GraphSpec("Vertical speed (m/s)", ["position.*:vvel_mps", "telemetry.*:speed_mps"])]


#: Friendly legend suffixes for the default series; anything else shows its field name.
SERIES_NAMES = {("position", "alt_m"): "GPS MSL", ("telemetry", "height_m"): "AGL",
                ("position", "vvel_mps"): "GPS", ("telemetry", "speed_mps"): ""}
#: "Show last" choices (seconds; 0 = everything kept).
PLOT_WINDOWS = [("all", 0), ("10 s", 10), ("30 s", 30), ("1 min", 60), ("2 min", 120),
                ("5 min", 300), ("10 min", 600), ("30 min", 1800)]


def is_number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool)


class TelemetryPanel(Panel):
    """Latest value of every field per source, plus configurable live graphs.

    Plot controls: *Reset plots* clears history and restarts t = 0 (e.g. just
    before launch after a long time on the pad; recordings are unaffected),
    *Show last* scrolls a fixed time window, *Graphs* chooses which fields each
    graph shows (also: right-click a field in the table). Only plotted fields
    keep history, so a newly added field starts from the moment it's added.
    """

    title = "Telemetry"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("telemetry.*", "position.*")
        self.latest: dict[str, dict[str, Any]] = {}
        self.dirty: set[str] = set()
        self.items: dict[str, QTreeWidgetItem] = {}
        self.children: dict[str, dict[str, QTreeWidgetItem]] = {}
        self.t0 = time.time()
        ui = api.ui_settings
        self.plot_period = 1.0 / ui.plot_hz
        self.plot_points = ui.plot_points
        self._last_plot = 0.0
        self.window_s = float(self.opts["window_s"])
        self.graphs: list[GraphSpec] = default_graphs()
        self.numeric: dict[str, set[str]] = {}  # topic key -> numeric field names seen
        self.series: dict[tuple[str, str], RingSeries] = {}  # (topic key, field)
        self.curves: dict[tuple[int, str, str], Any] = {}  # (graph index, key, field)
        self.plot_items: list[Any] = []
        self._plotted: dict[tuple[str, str], bool] = {}  # routing cache
        self._colors: dict[tuple[str, str], int] = {}
        self.ds_factor = DS_FACTOR_MAX  # adapted to paint cost, see _adapt_detail

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Field", "Value"])
        self.tree.setFont(MONO)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)

        pg.setConfigOptions(antialias=False)
        self.plots = TimedPlots()

        reset = QPushButton("Reset plots")
        reset.setToolTip("Clear plot history and restart t = 0 (recordings are not affected)")
        reset.clicked.connect(self.reset_plots)
        self.window_box = QComboBox()
        for label, secs in PLOT_WINDOWS:
            self.window_box.addItem(label, secs)
        self.window_box.setToolTip("Only show the most recent part of the history")
        self.window_box.currentIndexChanged.connect(
            lambda _i: self.set_window(self.window_box.currentData()))
        self.graph_btn = QToolButton(text="Graphs")
        self.graph_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.graph_btn.setToolTip("Choose what each graph shows; add, rename or remove graphs")
        self.graph_menu = QMenu(self.graph_btn)
        self.graph_menu.aboutToShow.connect(self._fill_graph_menu)
        self.graph_btn.setMenu(self.graph_menu)
        bar = QHBoxLayout()
        bar.addWidget(reset)
        bar.addWidget(QLabel("Show last"))
        bar.addWidget(self.window_box)
        bar.addWidget(self.graph_btn)
        bar.addStretch()
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(bar)
        rl.addWidget(self.plots)

        self.plot_area = right
        self.split = QSplitter()
        self.split.addWidget(self.tree)
        self.split.addWidget(right)
        self.split.setSizes([420, 800])
        lay = QVBoxLayout(self)
        lay.addWidget(self.split)
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("show_table", "Show value table", True),
            Opt("show_plots", "Show graphs", True),
            Opt("window_s", "Show last (s, 0 = all)", 0, "choice", [s for _l, s in PLOT_WINDOWS]),
            Opt("line_width", "Line width (px; above 1 is much slower to draw)", 1,
                minimum=1, maximum=8),
            Opt("antialias", "Smooth lines (slower)", False),
            Opt("legend", "Show legends", True),
            Opt("grid", "Show grid", True),
            Opt("table_font_pt", "Table font size (pt)", 12, minimum=6, maximum=40),
            Opt("expand_new", "Expand new sources in the table", True),
        ]

    def apply_options(self) -> None:
        o = self.opts
        self.tree.setVisible(o["show_table"])
        self.plot_area.setVisible(o["show_plots"])
        f = QFont(MONO)
        f.setPointSize(o["table_font_pt"])
        self.tree.setFont(f)
        self.rebuild_graphs()
        self.set_window(o["window_s"])

    # ---------------------------------------------------------------- graphs
    def on_theme(self) -> None:
        from . import theme

        t = theme.current()
        self.plots.setBackground(t.plot_bg)
        for p in self.plot_items:
            for ax in ("left", "bottom"):
                a = p.getAxis(ax)
                a.setPen(t.faint)
                a.setTextPen(t.muted)
            p.setTitle(p.titleLabel.text, color=t.muted)

    def rebuild_graphs(self) -> None:
        """Recreate the plot items from :attr:`graphs` (after any graph change)."""
        self.plots.clear()
        self.plot_items, self.curves, self._plotted = [], {}, {}
        # Thick or smoothed lines are 10-100x slower to draw: start them at lower
        # detail so the first paint doesn't hitch; _adapt_detail raises it if fast.
        heavy = self.opts["line_width"] > 1 or self.opts["antialias"]
        self.ds_factor = DS_FACTOR_MIN * 2 if heavy else DS_FACTOR_MAX
        self.plots.paint_s = 0.0
        for gi, g in enumerate(self.graphs):
            p = self.plots.addPlot(row=gi, col=0, title=g.title)
            p.showGrid(x=self.opts["grid"], y=self.opts["grid"], alpha=0.3)
            # Only draw what's on screen, decimated to the pixel width: keeps
            # 30 Hz redraws cheap even with long histories at high data rates.
            p.setClipToView(True)
            p.setDownsampling(auto=True, mode="peak")
            p.setAutoVisible(y=True)  # y autoscale follows the visible time window
            if self.opts["legend"]:
                p.addLegend(offset=(5, 5))
            p.setLabel("bottom", "t (s)")
            if self.plot_items:
                p.setXLink(self.plot_items[0])
            self.plot_items.append(p)
        self.on_theme()
        for key, fields in self.numeric.items():
            for fld in fields:
                self._route(key, fld)
        for s in self.series.values():
            s.dirty = True
        self._apply_window()

    def _route(self, key: str, fld: str) -> bool:
        """Is this series on any graph? Creates its history and curves the first time."""
        sk = (key, fld)
        on = self._plotted.get(sk)
        if on is not None:
            return on
        on = False
        for gi, g in enumerate(self.graphs):
            if g.matches(key, fld):
                on = True
                if sk not in self.series:
                    self.series[sk] = RingSeries(self.plot_points)
                curve = self.curves[(gi, key, fld)] = self.plot_items[gi].plot(
                    name=self.series_label(key, fld), pen=self._pen(key, fld),
                    antialias=self.opts["antialias"])
                curve.opts["autoDownsampleFactor"] = self.ds_factor
        self._plotted[sk] = on
        return on

    def series_label(self, key: str, fld: str) -> str:
        cat, _, src = key.partition(".")
        suffix = SERIES_NAMES.get((cat, fld), f"GPS {fld}" if cat == "position" else fld)
        return f"{self.api.label(src)} {suffix}".rstrip()

    def _pen(self, key: str, fld: str) -> Any:
        # Stable colour per series; booster dashed, sustainer solid.
        idx = self._colors.setdefault((key, fld), len(self._colors))
        src = key.partition(".")[2]
        dashed = self.api.vehicle(src.removesuffix(".gs")) == "booster"
        return pg.mkPen(pg.intColor(idx, hues=9), width=self.opts["line_width"],
                        style=Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)

    def set_graph_field(self, gi: int, key: str, fld: str, on: bool) -> None:
        self.graphs[gi].set(key, fld, on)
        self.rebuild_graphs()

    def add_graph(self, title: str, series: list[tuple[str, str]] = ()) -> None:
        self.graphs.append(GraphSpec(title, [f"{k}:{f}" for k, f in series]))
        self.rebuild_graphs()

    def remove_graph(self, gi: int) -> None:
        del self.graphs[gi]
        self.rebuild_graphs()

    def restore_default_graphs(self) -> None:
        self.graphs = default_graphs()
        self.rebuild_graphs()

    def reset_plots(self) -> None:
        """Forget plotted history and restart the time axis at 0 (now)."""
        self.t0 = time.time()
        for s in self.series.values():
            s.clear()
        for p in self.plot_items:
            p.enableAutoRange()
        self._redraw()

    def set_window(self, seconds: float) -> None:
        """Show only the last ``seconds`` of data (0 = all history)."""
        self.window_s = float(seconds or 0)
        self.opts["window_s"] = int(self.window_s)
        i = self.window_box.findData(seconds)
        if i >= 0 and i != self.window_box.currentIndex():
            self.window_box.setCurrentIndex(i)
        self._apply_window()

    def _apply_window(self) -> None:
        if not self.plot_items:
            return
        if self.window_s > 0:
            # Always end at "now" and look back the whole window, even when there is
            # less history than that (the left part is then empty, never "the future").
            now = time.time() - self.t0
            self.plot_items[0].setXRange(now - self.window_s, now, padding=0)
        else:
            for p in self.plot_items:
                p.enableAutoRange(x=True)
        for p in self.plot_items:
            p.enableAutoRange(y=True)

    # ------------------------------------------------------------------ menus
    def _fill_graph_menu(self) -> None:
        m = self.graph_menu
        m.clear()
        for gi, g in enumerate(self.graphs):
            sub = m.addMenu(g.title)
            for key in sorted(self.numeric):
                src_menu = sub.addMenu(self._key_label(key))
                for fld in sorted(self.numeric[key]):
                    a = src_menu.addAction(fld)
                    a.setCheckable(True)
                    a.setChecked(g.matches(key, fld))
                    a.toggled.connect(lambda on, gi=gi, k=key, f=fld: self.set_graph_field(gi, k, f, on))
            if not self.numeric:
                sub.addAction("(no data yet)").setEnabled(False)
            sub.addSeparator()
            sub.addAction("Rename…").triggered.connect(lambda _=False, gi=gi: self._rename(gi))
            sub.addAction("Remove graph").triggered.connect(lambda _=False, gi=gi: self.remove_graph(gi))
        m.addSeparator()
        m.addAction("Add graph…").triggered.connect(self._add_graph_dialog)
        m.addAction("Restore default graphs").triggered.connect(self.restore_default_graphs)

    def _tree_menu(self, pos: Any) -> None:
        item = self.tree.itemAt(pos)
        sk = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if not sk:
            return
        key, fld = sk
        m = QMenu(self.tree)
        plot_on = m.addMenu(f"Plot {fld} on")
        for gi, g in enumerate(self.graphs):
            a = plot_on.addAction(g.title)
            a.setCheckable(True)
            a.setChecked(g.matches(key, fld))
            a.toggled.connect(lambda on, gi=gi: self.set_graph_field(gi, key, fld, on))
        plot_on.addSeparator()
        plot_on.addAction("New graph").triggered.connect(lambda: self.add_graph(fld, [(key, fld)]))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _rename(self, gi: int) -> None:
        title, ok = QInputDialog.getText(self, "Rename graph", "Title:", text=self.graphs[gi].title)
        if ok and title:
            self.graphs[gi].title = title
            self.rebuild_graphs()

    def _add_graph_dialog(self) -> None:
        title, ok = QInputDialog.getText(self, "Add graph", "Title (then pick fields in Graphs):")
        if ok and title:
            self.add_graph(title)

    def _key_label(self, key: str) -> str:
        veh = self.api.vehicle(key.partition(".")[2].removesuffix(".gs"))
        return f"{veh.upper()} · {key}" if veh in VEHICLE_COLORS else key

    # ------------------------------------------------------------ persistence
    def save_state(self) -> dict[str, Any]:
        return {**super().save_state(), "graphs": [asdict(g) for g in self.graphs]}

    def restore_state(self, state: dict[str, Any]) -> None:
        self.graphs = [GraphSpec(**g) for g in state.get("graphs", [])] or default_graphs()
        super().restore_state(state)

    # -------------------------------------------------------------------- tick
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
            if t < 0:  # queued before a reset
                continue
            known = self.numeric.get(key)
            if known is None:
                known = self.numeric[key] = set()
            for fld, v in d.items():
                if not is_number(v):
                    continue
                if fld not in known:
                    known.add(fld)
                if self._route(key, fld):
                    self.series[(key, fld)].append(t, float(v))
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
                item.setExpanded(self.opts["expand_new"])
            children = self.children.setdefault(key, {})
            for k, v in self.latest[key].items():
                text = fmt_value(v)
                child = children.get(k)
                if child is None:
                    child = children[k] = QTreeWidgetItem(item, [k, text])
                    if is_number(v):
                        child.setData(0, Qt.ItemDataRole.UserRole, (key, k))
                        child.setToolTip(0, "right-click to plot")
                elif child.text(1) != text:
                    child.setText(1, text)
        self.dirty.clear()
        now = time.monotonic()
        # Adaptive rate: if painting is slow (long history, thick lines, big
        # window) redraw less often instead of starving the rest of the UI.
        period = max(self.plot_period, self.plots.paint_s / PLOT_BUDGET)
        if now - self._last_plot >= period:
            self._last_plot = now
            self._adapt_detail()
            self._redraw()

    def _adapt_detail(self) -> None:
        """Keep each paint short: one slow paint freezes the whole window, which
        a lower redraw rate alone cannot fix. Halve the points drawn while
        paints are slow; restore detail once they are fast again."""
        paint = self.plots.paint_s
        f = self.ds_factor
        if paint > SLOW_PAINT_S and f > DS_FACTOR_MIN:
            f = max(DS_FACTOR_MIN, f / 2)
        elif paint < FAST_PAINT_S and f < DS_FACTOR_MAX:
            f = min(DS_FACTOR_MAX, f * 2)
        else:
            return
        self.ds_factor = f
        self.plots.paint_s = (SLOW_PAINT_S + FAST_PAINT_S) / 2  # judge the new level afresh
        for c in self.curves.values():
            c.opts["autoDownsampleFactor"] = f
        for s in self.series.values():
            s.dirty = True  # re-render every curve at the new detail level

    def _redraw(self) -> None:
        for (_gi, key, fld), curve in self.curves.items():
            s = self.series[(key, fld)]
            if s.dirty:
                x, y = s.view()
                curve.setData(x, y, skipFiniteCheck=True)
        for s in self.series.values():
            s.dirty = False
        if self.window_s > 0:
            self._apply_window()


# --------------------------------------------------------------------- trackers
#: Tracker device states (the firmware's, plus "offline" when the port is closed).
TRACKER_STATES = {"idle": ("#2e7d32", "READY"), "moving": ("#1565c0", "MOVING"),
                  "homing": ("#1565c0", "HOMING"), "limit": ("#ef6c00", "AT LIMIT"),
                  "disabled": ("#555555", "MOTORS OFF"), "nolink": ("#c62828", "LINK LOST"),
                  "fault": ("#c62828", "FAULT"), "unknown": ("#555555", "NO DATA"),
                  "offline": ("#c62828", "OFFLINE")}
COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


def compass_name(az: float) -> str:
    return COMPASS[int((az % 360) / 22.5 + 0.5) % 16]


class TrackerWidget(QGroupBox):
    """One tracker: what it is doing (big), where it points and was told to (big), a drawing of
    both, then the controls. Nothing changes size as the values change (that reflowed the panel)."""

    def __init__(self, api: StationAPI, name: str):
        veh = api.vehicle(name)
        super().__init__(f"{name}  →  tracks {veh.upper()}" if veh in VEHICLE_COLORS else name)
        if veh in VEHICLE_COLORS:
            self.setStyleSheet(f"QGroupBox{{border:2px solid {VEHICLE_COLORS[veh]};"
                               "border-radius:6px;margin-top:14px;padding-top:6px;font-weight:700}"
                               "QGroupBox::title{subcontrol-origin:margin;left:8px}")
        self.api, self.name = api, name
        self.state: dict[str, Any] = {}
        self.aim: dict[str, Any] | None = None

        # --- status: one big badge, the mode, the zero
        self.badge = QLabel("NO DATA")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mode = QPushButton("MANUAL")
        self.mode.setCheckable(True)
        self.mode.setToolTip("Auto: follow the rocket's GPS. Any manual command switches to manual.")
        self.mode.clicked.connect(self._toggle_mode)
        self.zero_lbl = QLabel()
        self.zero_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.zero_lbl.setMinimumWidth(1)
        status = QHBoxLayout()
        status.addWidget(self.badge)
        status.addWidget(self.mode)
        status.addWidget(self.zero_lbl, 1)
        self.zero_pad = QPushButton("Zero on pad")
        self.zero_pad.setToolTip("Aim the tracker at the rocket on the pad, then press: the station\n"
                                 "tells it the pad's direction, so auto-aim knows which way it faces.\n"
                                 "Needs station.pad and the tracker's location.")
        self.zero_pad.clicked.connect(lambda: self._send("zero_pad"))
        status.addWidget(self.zero_pad)

        # --- readouts: rows NOW / COMMANDED / ROCKET / SERVOS, columns az and el
        self.view = PointingView(VEHICLE_COLORS.get(veh, "#4fc3f7"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.cells: dict[str, tuple[QLabel, QLabel]] = {}
        rows = (("now", "POINTING", "#f5f5f5"), ("cmd", "COMMANDED", "#ffb300"),
                ("aim", "ROCKET", VEHICLE_COLORS.get(veh, "#4fc3f7")), ("servo", "SERVOS", "#9e9e9e"))
        for c, head in ((1, "AZ"), (2, "EL")):
            h = QLabel(head)
            h.setStyleSheet("color:#9e9e9e;font-weight:700")
            h.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(h, 0, c)
        for r, (key, title, color) in enumerate(rows, 1):
            t = QLabel(title)
            t.setStyleSheet(f"color:{color};font-weight:700")
            grid.addWidget(t, r, 0)
            pair = (QLabel("—"), QLabel("—"))
            for c, lbl in enumerate(pair, 1):
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                lbl.setStyleSheet(f"color:{color}")
                grid.addWidget(lbl, r, c)
            self.cells[key] = pair
        self.where = QLabel()  # "facing NE · 2.31 km to the rocket"
        self.where.setStyleSheet("color:#bdbdbd")
        self.where.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.where.setMinimumWidth(1)
        grid.addWidget(self.where, len(rows) + 1, 0, 1, 3)
        grid.setRowStretch(len(rows) + 2, 1)  # numbers stay together at the top
        # The nudge pad: drag to offset auto-aim from the rocket (lag, pointing error).
        self.nudge = NudgePad(20.0, VEHICLE_COLORS.get(veh, "#4fc3f7"))
        self.nudge.changed = self._nudged
        self._nudge_timer = QTimer(self)
        self._nudge_timer.setSingleShot(True)
        self._nudge_timer.setInterval(100)  # at most 10 a second while dragging
        self._nudge_timer.timeout.connect(
            lambda: self._send("nudge", daz=self.nudge.daz, **{"del": self.nudge.del_}))
        center = QPushButton("Center")
        center.setToolTip("Offset back to zero: aim straight at the rocket")
        center.clicked.connect(lambda: self.nudge.set_offset(0.0, 0.0))
        ncol = QVBoxLayout()
        ncol.setSpacing(2)
        nt = QLabel("OFFSET")
        nt.setStyleSheet("color:#9e9e9e;font-weight:700")
        nt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ncol.addWidget(nt)
        ncol.addWidget(self.nudge, 1)
        ncol.addWidget(center)
        self.nudge_box = QWidget()
        self.nudge_box.setLayout(ncol)
        ncol.setContentsMargins(0, 0, 0, 0)
        numbers = QHBoxLayout()
        numbers.addLayout(grid)
        numbers.addWidget(self.nudge_box)

        # Drawing beside the numbers when there is room, above them when the tracker is narrow.
        self.body = body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        body.addWidget(self.view, 1)
        body.addLayout(numbers)

        # --- controls
        btns = QHBoxLayout()
        for label, cmd in (("Enable", "enable"), ("Disable", "disable"), ("Stop", "stop"),
                           ("Home", "home"), ("Reset", "reset")):  # (STATUS goes every second anyway)
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, c=cmd: self._send(c))
            btns.addWidget(b)

        self.az_in = QDoubleSpinBox(minimum=-360, maximum=720, decimals=2, singleStep=1.0)
        self.el_in = QDoubleSpinBox(minimum=-180, maximum=180, decimals=2, singleStep=1.0)
        point = QPushButton("Point")
        point.setToolTip("Point at this compass azimuth and elevation")
        point.clicked.connect(lambda: self._send("point", az=self.az_in.value(), el=self.el_in.value()))
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Az°"))
        prow.addWidget(self.az_in)
        prow.addWidget(QLabel("El°"))
        prow.addWidget(self.el_in)
        prow.addWidget(point)
        prow.addStretch()
        for spin in (self.az_in, self.el_in):
            spin.setMaximumWidth(QFontMetrics(spin.font()).horizontalAdvance("−888.88") + 40)
        # Servo polarity: a servo mounted the other way round turns the wrong way.
        self.invert: dict[str, QCheckBox] = {}
        for axis in ("az", "el"):
            cb = QCheckBox(f"Invert {axis}")
            cb.setToolTip(f"The {axis} servo turns the other way: flip its commands and readings.\n"
                          f"Saved as invert_{axis} in the config file.")
            cb.toggled.connect(lambda on, a=axis: self._set_invert(a, on))
            self.invert[axis] = cb

        # Sliders (bench testing): drag and the tracker follows, at most 10 commands a second.
        # Both are relative to the tracker's own zero (AXES), never to north: az 0 = where the
        # pan servo was zeroed, -180..180 its whole sweep, so a drag has no seam to swing across.
        self.sliders: list[QSlider] = []
        self.slide_labels: list[QLabel] = []
        srow = QHBoxLayout()  # one row: each axis's label and slider side by side
        for axis in ("Az", "El"):
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setMinimumWidth(60)
            sl.setRange(-1800, 1800)  # tenths of a degree
            sl.setProperty("name", axis)
            sl.setToolTip(f"{axis} from the tracker's zero (not from north)")
            sl.valueChanged.connect(self._slide_moved)
            lab = QLabel(f"{axis} 0.0°")
            lab.setFixedWidth(QFontMetrics(lab.font()).horizontalAdvance("Az −180.0°") + 4)
            lab.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.sliders.append(sl)
            self.slide_labels.append(lab)
            srow.addWidget(lab)
            srow.addWidget(sl, 1)
        for cb in self.invert.values():
            srow.addWidget(cb)
        self._slide_timer = QTimer(self)
        self._slide_timer.setSingleShot(True)
        self._slide_timer.setInterval(100)
        self._slide_timer.timeout.connect(self._slide_send)
        self._slide_quiet = False

        self.controls = QWidget()
        cl = QVBoxLayout(self.controls)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addLayout(btns)
        cl.addLayout(prow)
        cl.addLayout(srow)

        # --- details: 2 fixed lines, never wrapped (wrapped labels under-report their height
        # and got cut off), clipped when narrow, the whole of it in the tooltip
        self.info = QLabel("device: —\nlast ack: —")
        self.info.setStyleSheet("color:#9e9e9e")
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.info.setMinimumWidth(1)

        lay = QVBoxLayout(self)
        lay.addLayout(status)
        lay.addLayout(body, 1)
        lay.addWidget(self.controls)
        lay.addWidget(self.info)
        self.err = ""
        self.configure(18, True, True, True)
        self.update_state({})

    DRAWING_MIN = 150  # px wide before the drawing goes beside the numbers

    def resizeEvent(self, e: Any) -> None:  # noqa: N802 - Qt API
        # (The drawing's own minimum is tiny so it never holds the tracker wide; it gets this.)
        wide = e.size().width() >= self.DRAWING_MIN + self.body.itemAt(1).minimumSize().width() + 12
        want = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self.body.direction() != want:
            self.body.setDirection(want)
        super().resizeEvent(e)

    def configure(self, angle_pt: int, controls: bool, aim: bool, details: bool,
                  graphic: bool = True) -> None:
        """``angle_pt``: size of the POINTING numbers; COMMANDED and the rest scale from it."""
        sizes = {"now": angle_pt, "cmd": max(8, round(angle_pt * 0.8)),
                 "aim": max(8, round(angle_pt * 0.6)), "servo": max(8, round(angle_pt * 0.5))}
        for key, (a, e) in self.cells.items():
            f = QFont(MONO)
            f.setPointSize(sizes[key])
            f.setBold(key in ("now", "cmd"))
            fm = QFontMetrics(f)  # widest each can be: az 0..360, el -180..180
            for lbl, widest in ((a, "888.8°"), (e, "−188.8°")):
                lbl.setFont(f)
                lbl.setFixedWidth(fm.horizontalAdvance(widest) + 2)
        bf = QFont()
        bf.setPointSize(max(10, round(angle_pt * 0.6)))
        bf.setBold(True)
        self.badge.setFont(bf)
        self.badge.setFixedWidth(QFontMetrics(bf).horizontalAdvance("MOTORS OFF") + 24)
        self.mode.setFont(bf)
        self.mode.setFixedWidth(QFontMetrics(bf).horizontalAdvance("MANUAL") + 24)
        for key in ("aim",):
            for lbl in self.cells[key]:
                lbl.setVisible(aim)
        self.controls.setVisible(controls)
        self.info.setVisible(details)
        self.view.setVisible(graphic)

    def _send(self, cmd: str, **kw: Any) -> None:
        try:
            self.api.send(self.name, cmd, **kw)
        except Exception as e:  # noqa: BLE001
            self.info.setText(f"error: {e}")

    def _slide_moved(self) -> None:
        for sl, lab in zip(self.sliders, self.slide_labels, strict=True):
            lab.setText(f"{sl.property('name')} {sl.value() / 10:.1f}°")
        if not self._slide_quiet and not self._slide_timer.isActive():
            self._slide_timer.start()

    def _slide_send(self) -> None:
        a, b = (sl.value() / 10 for sl in self.sliders)
        self._send("axes", pan=a, tilt=b)

    def _toggle_mode(self) -> None:
        self._send("set_mode", mode="auto" if self.mode.isChecked() else "manual")

    def _nudged(self, _daz: float, _del: float) -> None:
        if not self._nudge_timer.isActive():
            self._nudge_timer.start()

    def _set_invert(self, axis: str, on: bool) -> None:
        self._send("set_invert", **{axis: on})
        try:
            saved = self.api.save_option(self.name, f"invert_{axis}", on)
        except Exception:  # noqa: BLE001 - not saved is said below, never a crash
            saved = False
        if not saved:
            self.info.setText(f"invert_{axis}: {on} until restart (not saved: no config file)")

    @staticmethod
    def _deg(v: float | None) -> str:
        return "—" if v is None else f"{v + 0.0:.1f}°".replace("-", "−").replace("−0.0°", "0.0°")

    def _set(self, key: str, az: float | None, el: float | None) -> None:
        for lbl, v in zip(self.cells[key], (az, el), strict=True):
            t = self._deg(v)
            if lbl.text() != t:
                lbl.setText(t)

    def update_state(self, s: dict[str, Any]) -> None:
        self.state = s
        connected = bool(s.get("connected"))
        dev = s.get("device_state") or "unknown"
        color, word = TRACKER_STATES.get("offline" if not connected else dev, ("#555555", dev.upper()))
        if self.badge.text() != word:
            self.badge.setText(word)
            self.badge.setStyleSheet(f"background:{color};color:white;border-radius:4px;padding:2px 6px")
        auto = s.get("mode") == "auto"
        self.mode.setChecked(auto)
        self.mode.setText("AUTO" if auto else "MANUAL")
        self.mode.setStyleSheet("background:#2e7d32;color:white" if auto else "")

        az, el = s.get("az"), s.get("el")
        self._set("now", az, el)
        tgt = s.get("target")
        self._set("cmd", *(tgt if tgt else (None, None)))
        self._set("servo", s.get("pan"), s.get("tilt"))
        if s.get("nudge_max"):
            self.nudge.limit = float(s["nudge_max"])
        nudge = s.get("nudge") or [0.0, 0.0]
        if not self._nudge_timer.isActive() and not QApplication.mouseButtons() \
                and (self.nudge.daz, self.nudge.del_) != tuple(nudge):
            self.nudge.set_offset(*nudge, notify=False)  # the station's value (another window…)
        for axis, cb in self.invert.items():
            on = bool((s.get("invert") or {}).get(axis))
            if cb.isChecked() != on:
                cb.blockSignals(True)
                cb.setChecked(on)
                cb.blockSignals(False)

        zero, pad = s.get("zero"), s.get("pad")
        if zero:
            what = "on the pad" if zero.get("pad") else f"at az {zero['az']:.1f}°"
            ztext = f"ZEROED {what} {time.strftime('%H:%M', time.localtime(zero['time']))}"
            zstyle = "color:#81c784;font-weight:700"
        else:
            ztext = "NOT ZEROED" if pad else "NOT ZEROED (no pad set)"
            zstyle = "color:#ffb300;font-weight:700"
        if self.zero_lbl.text() != ztext:
            self.zero_lbl.setText(ztext)
            self.zero_lbl.setStyleSheet(zstyle)
            self.zero_lbl.setToolTip(ztext + (f"\npad is az {pad['az']:.1f}°, el {pad['el']:.1f}°, "
                                              f"{pad['range_m']:.0f} m from the tracker" if pad else ""))
        self.zero_pad.setEnabled(pad is not None and connected)

        self._where()
        loc = s.get("location")
        loc_s = f"{loc['lat']:.5f}, {loc['lon']:.5f}, {loc['alt_m']:.0f} m" if loc else "NOT SET"
        ident = s.get("device_id") or {}
        dev_s = f"{ident.get('name', '?')}, firmware {ident.get('firmware', '?')}" if ident else "no ID yet"
        text = (f"{dev_s}   ·   location {loc_s}\n"
                f"last ack: {s.get('last_ack') or '—'}   last error: {s.get('last_error') or '—'}")
        if text != self.info.text():
            self.info.setText(text)
            self.info.setToolTip(text)
        self.view.set_state(s, self.aim)

    def _where(self) -> None:
        s, parts = self.state, []
        if s.get("az") is not None:
            parts.append(f"facing {compass_name(s['az'])}")
        if self.aim:
            parts.append(f"rocket {self.aim['range_m'] / 1000:.2f} km away")
        t = "   ·   ".join(parts)
        if self.where.text() != t:
            self.where.setText(t)

    def update_solution(self, sol: dict[str, Any] | None, source: str) -> None:
        if not sol:
            return
        self.aim = sol
        self._set("aim", sol["az"], sol["el"])
        self.cells["aim"][0].setToolTip(f"auto-aim from {source}")
        self._where()
        self.view.set_state(self.state, sol)


class TrackerPanel(Panel):
    title = "Trackers"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.sub = api.subscribe("tracker.*", "autoaim.*")
        self.grid = QGridLayout(self)
        self.widgets: dict[str, TrackerWidget] = {
            n: TrackerWidget(api, n) for n in api.plugin_names("tracker")}
        self.empty = QLabel("No tracker plugins configured (or all hidden in Options).")
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("hidden", "Hide trackers", [], "set", lambda: list(self.widgets)),
            Opt("columns", "Columns (0 = as many as fit)", 0, minimum=0, maximum=6),
            Opt("angle_pt", "Readout size (pt)", 18, minimum=8, maximum=96),
            Opt("show_graphic", "Show pointing drawing", True),
            Opt("show_controls", "Show buttons and manual point", True),
            Opt("show_aim", "Show auto-aim solution", True),
            Opt("show_details", "Show device details", True),
        ]

    def apply_options(self) -> None:
        o = self.opts
        shown = [w for n, w in self.widgets.items() if n not in o["hidden"]]
        for n, w in self.widgets.items():
            w.setVisible(n not in o["hidden"])
            w.configure(o["angle_pt"], o["show_controls"], o["show_aim"], o["show_details"],
                        o["show_graphic"])
        self._cols = self.columns(shown)
        regrid(self.grid, shown or [self.empty], self._cols)

    def columns(self, shown: list[QWidget]) -> int:
        """The configured count, or side by side as far as each tracker still fits its width."""
        if self.opts["columns"] or not shown:
            return int(self.opts["columns"]) or 1
        need = max(w.minimumSizeHint().width() for w in shown) + self.grid.horizontalSpacing()
        return max(1, min(len(shown), (self._visible_width() - 12) // max(1, need)))

    def _visible_width(self) -> int:
        """The width on screen: a scroll area hosting the panel stretches it to its minimum."""
        p = self.parentWidget()
        while p is not None and not isinstance(p, QAbstractScrollArea):
            p = p.parentWidget()
        return p.viewport().width() if p is not None else self.width()

    def _refit(self) -> None:
        shown = [w for n, w in self.widgets.items() if n not in self.opts["hidden"]]
        if not self.opts["columns"] and self.columns(shown) != getattr(self, "_cols", 0):
            self.apply_options()

    def resizeEvent(self, e: Any) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(e)
        self._refit()

    def tick(self, visible: bool) -> None:
        if visible:
            self._refit()  # the dock may have narrowed without resizing the (scrolled) panel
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
        self.buttons = QWidget()
        btns = QHBoxLayout(self.buttons)
        btns.setContentsMargins(0, 0, 0, 0)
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
        lay.addWidget(self.buttons)
        lay.addWidget(self.msgs)
        self.max_msgs, self.good_pct, self.warn_pct = 6, 90.0, 50.0
        self._msg_lines: list[str] = []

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
            color = ("#c62828" if bad or (q or 0) < self.warn_pct
                     else "#b7950b" if q < self.good_pct else "#2e7d32")
            bar.setStyleSheet(f"QProgressBar::chunk{{background:{color}}}")
            self.stats[r].setText(f"rx {d.get('rx', '—')}  miss {d.get('miss', '—')}  "
                                  f"last {d.get('last', '—')}")

    def add_message(self, text: str) -> None:
        self._msg_lines = (self._msg_lines + [text])[-max(self.max_msgs, 1):]
        self.msgs.setText("\n".join(self._msg_lines[-self.max_msgs:] if self.max_msgs else []))


class LoRaWidget(QGroupBox):
    """The WINTER LoRa receiver: signal of the last packet, packet count, radio settings."""

    def __init__(self, api: StationAPI, name: str):
        super().__init__(f"{api.label(name)}  (LoRa receiver)")
        self.api, self.name = api, name
        big = QFont()
        big.setPointSize(16)
        big.setBold(True)
        self.head = QLabel("no packets yet")
        self.head.setFont(big)
        self.bar = QProgressBar(minimum=-130, maximum=-30, textVisible=True)
        self.bar.setValue(-130)
        self.bar.setFormat("RSSI —")
        self.stats = QLabel("waiting for the receiver…")
        self.cfg = QLabel("")
        self.cfg.setFont(MONO)
        self.cfg.setWordWrap(True)
        self.buttons = QWidget()
        btns = QHBoxLayout(self.buttons)
        btns.setContentsMargins(0, 0, 0, 0)
        for label, cmd in (("Status", "status"), ("Reset stats", "reset"), ("Show CFG", "config")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, c=cmd: self._send(c))
            btns.addWidget(b)
        self.msgs = QLabel("")
        self.msgs.setWordWrap(True)
        self.msgs.setFont(MONO)
        lay = QVBoxLayout(self)
        lay.addWidget(self.head)
        lay.addWidget(self.bar)
        lay.addWidget(self.stats)
        lay.addWidget(self.cfg)
        lay.addWidget(self.buttons)
        lay.addWidget(self.msgs)
        self.max_msgs, self.good_rssi, self.warn_rssi = 6, -100.0, -115.0
        self._msg_lines: list[str] = []
        self._last_pkt: float | None = None  # monotonic time of the last packet seen here
        self._rx: Any = "—"
        self._noise: Any = "—"
        self._cfg_asked = 0.0  # the CFG at connect came before this panel: ask again

    def _send(self, cmd: str) -> None:
        try:
            self.api.send(self.name, cmd)
        except Exception as e:  # noqa: BLE001
            self.msgs.setText(f"error: {e}")

    def update_link(self, rssi: float, snr: float | None) -> None:
        self._last_pkt = time.monotonic()
        snr_txt = "—" if snr is None else f"{snr:.1f}"
        self.head.setText(f"RSSI {rssi:.0f} dBm   SNR {snr_txt} dB")
        self.bar.setValue(int(max(-130, min(-30, rssi))))
        self.bar.setFormat(f"RSSI {rssi:.0f} dBm")
        color = ("#c62828" if rssi < self.warn_rssi
                 else "#b7950b" if rssi < self.good_rssi else "#2e7d32")
        self.bar.setStyleSheet(f"QProgressBar::chunk{{background:{color}}}")

    def update_status(self, p: dict[str, Any]) -> None:
        self._rx, self._noise = p.get("rx", "—"), p.get("noise", "—")
        if p.get("rssi") is not None and self._last_pkt is None:
            self.update_link(p["rssi"], p.get("snr"))

    def update_config(self, p: dict[str, Any]) -> None:
        bad = "" if p.get("radio_ok", True) else "   RADIO NOT FOUND"
        bw = p.get("bw")
        bw_txt = f"{bw / 1000:g} kHz" if isinstance(bw, (int, float)) else "?"
        freq = p.get("freq")
        f_txt = f"{freq / 1e6:g} MHz" if isinstance(freq, (int, float)) else "?"
        sync = p.get("sync")
        sync_txt = f"0x{sync:02X}" if isinstance(sync, int) else "?"
        self.cfg.setText(f"{f_txt}  SF{p.get('sf', '?')}  {bw_txt}  CR 4/{p.get('cr', '?')}  "
                         f"preamble {p.get('pre', '?')}  sync {sync_txt}  "
                         f"CRC {'on' if p.get('crc') else 'off'}{bad}")
        self.cfg.setStyleSheet("color:#c62828;font-weight:bold" if bad else "")
        self._cfg_asked = -1.0

    def refresh(self) -> None:
        now = time.monotonic()
        if self._cfg_asked >= 0 and now - self._cfg_asked > 3.0:
            self._cfg_asked = now
            try:
                self.api.send(self.name, "config")
            except Exception:  # noqa: BLE001 - not connected yet; try again later
                pass
        age = "—" if self._last_pkt is None else f"{time.monotonic() - self._last_pkt:.1f} s ago"
        self.stats.setText(f"packets {self._rx}   last {age}   noise floor {self._noise} dBm")

    def add_message(self, text: str) -> None:
        self._msg_lines = (self._msg_lines + [text])[-max(self.max_msgs, 1):]
        self.msgs.setText("\n".join(self._msg_lines[-self.max_msgs:] if self.max_msgs else []))


class RadiosPanel(Panel):
    title = "Radios"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        div_names = api.plugin_names("e32_diversity")
        lora_names = api.plugin_names("lora_rx")
        names = lora_names + div_names
        self.sub = api.subscribe(*(f"telemetry.{n}" for n in names)) if names else None
        self.grid = QGridLayout(self)
        self.widgets: dict[str, QGroupBox] = {n: LoRaWidget(api, n) for n in lora_names}
        self.widgets.update({n: DiversityWidget(api, n) for n in div_names})
        self.empty = QLabel("No radio receivers configured (or all hidden in Options).")
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("hidden", "Hide receivers", [], "set", lambda: list(self.widgets)),
            Opt("columns", "Columns", 1, minimum=1, maximum=4),
            Opt("show_buttons", "Show command buttons", True),
            Opt("message_lines", "Reply lines shown", 6, minimum=0, maximum=50),
            Opt("good_pct", "Green above quality (%)", 90.0, minimum=0, maximum=100),
            Opt("warn_pct", "Red below quality (%)", 50.0, minimum=0, maximum=100),
            Opt("good_rssi", "LoRa: green above RSSI (dBm)", -100.0, minimum=-140, maximum=0),
            Opt("warn_rssi", "LoRa: red below RSSI (dBm)", -115.0, minimum=-140, maximum=0),
        ]

    def apply_options(self) -> None:
        o = self.opts
        shown = [w for n, w in self.widgets.items() if n not in o["hidden"]]
        regrid(self.grid, shown or [self.empty], o["columns"])
        for w in self.widgets.values():
            w.buttons.setVisible(o["show_buttons"])
            w.msgs.setVisible(o["message_lines"] > 0)
            w.max_msgs = o["message_lines"]
            if isinstance(w, LoRaWidget):
                w.good_rssi, w.warn_rssi = o["good_rssi"], o["warn_rssi"]
            else:
                w.good_pct, w.warn_pct = o["good_pct"], o["warn_pct"]

    def tick(self, visible: bool) -> None:
        if self.sub is None:
            return
        for m in self.sub.drain():
            w = self.widgets.get(m.topic.split(".", 1)[1])
            if w is None or not isinstance(m.data, dict):
                continue
            t = m.data.get("type")
            if isinstance(w, LoRaWidget):
                if t == "status":
                    w.update_status(m.data)
                elif t == "config":
                    w.update_config(m.data)
                elif t == "message":
                    w.add_message(m.data["text"])
                elif "rssi_dbm" in m.data:  # a packet
                    w.update_link(m.data["rssi_dbm"], m.data.get("snr_db"))
            elif t == "status":
                w.update_status(m.data)
            elif t == "message":
                w.add_message(m.data["text"])
        for w in self.widgets.values():
            if isinstance(w, LoRaWidget):
                w.refresh()


# ------------------------------------------------------------------------ video
class VideoPanel(Panel):
    title = "Video"

    def __init__(self, api: StationAPI):
        super().__init__(api)
        self.names = api.plugin_names("video")
        self.grid = QGridLayout(self)
        self.labels: dict[str, QLabel] = {}
        self.boxes: dict[str, QGroupBox] = {}
        for n in self.names:
            box = self.boxes[n] = QGroupBox(api.label(n))
            v = QVBoxLayout(box)
            lbl = QLabel("no frame")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("background:#000;color:#888")
            v.addWidget(lbl)
            self.labels[n] = lbl
        self.empty = QLabel("No video plugins configured (or all hidden in Options).")
        self._last = 0.0
        # The last frame drawn per camera. Held (not its id()): once a frame is freed,
        # CPython may give the next one the same id, and comparing ids then skipped
        # every new frame for good: the "camera froze" bug.
        self._shown: dict[str, Any] = {}
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("hidden", "Hide cameras", [], "set", lambda: list(self.names)),
            Opt("columns", "Columns", 2, minimum=1, maximum=6),
            Opt("fps", "Display rate (fps; recording unaffected)", 15, minimum=1, maximum=60),
            Opt("keep_aspect", "Keep aspect ratio", True),
            Opt("smooth", "Smooth scaling (slower)", False),
            Opt("show_titles", "Show camera names", True),
            Opt("min_width", "Minimum width per camera (px)", 320, minimum=80, maximum=1920),
        ]

    def apply_options(self) -> None:
        o = self.opts
        shown = [self.boxes[n] for n in self.names if n not in o["hidden"]]
        regrid(self.grid, shown or [self.empty], o["columns"])
        for n, box in self.boxes.items():
            box.setTitle(self.api.label(n) if o["show_titles"] else "")
            self.labels[n].setMinimumSize(o["min_width"], o["min_width"] * 9 // 16)
        self._shown.clear()  # redraw with the new scaling

    def tick(self, visible: bool) -> None:
        now = time.monotonic()
        if not visible or now - self._last < 1 / self.opts["fps"]:
            return
        self._last = now
        aspect = (Qt.AspectRatioMode.KeepAspectRatio if self.opts["keep_aspect"]
                  else Qt.AspectRatioMode.IgnoreAspectRatio)
        mode = (Qt.TransformationMode.SmoothTransformation if self.opts["smooth"]
                else Qt.TransformationMode.FastTransformation)
        for n, lbl in self.labels.items():
            if n in self.opts["hidden"]:
                continue
            f = self.api.latest_frame(n)
            if f is None or f is self._shown.get(n):
                continue
            self._shown[n] = f
            h, w = f.shape[:2]
            img = QImage(f.data, w, h, f.strides[0], QImage.Format.Format_BGR888)
            lbl.setPixmap(QPixmap.fromImage(img).scaled(lbl.size(), aspect, mode))


# ----------------------------------------------------------------------- stream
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
        self.banner.setWordWrap(True)  # long NO-GO lists must not widen the window
        self.bus.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.addWidget(self.banner)
        lay.addWidget(self.table)
        lay.addWidget(self.bus)
        self._last = 0.0
        self.go = False
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("refresh_s", "Refresh every (s)", 0.5, minimum=0.1, maximum=10),
            Opt("sort", "Sort rows by", "vehicle", "choice", ["vehicle", "name", "type", "state"]),
            Opt("hide_ok", "Only show problems (hide OK rows)", False),
            Opt("hidden_columns", "Hide columns", [], "set", self.COLS[1:]),
            Opt("banner_pt", "GO/NO-GO banner size (pt)", 20, minimum=8, maximum=96),
            Opt("show_banner", "Show GO/NO-GO banner", True),
            Opt("show_bus", "Show bus statistics", True),
        ]

    def apply_options(self) -> None:
        o = self.opts
        f = self.banner.font()
        f.setPointSize(o["banner_pt"])
        self.banner.setFont(f)
        self.banner.setVisible(o["show_banner"])
        self.bus.setVisible(o["show_bus"])
        for c, name in enumerate(self.COLS):
            self.table.setColumnHidden(c, name in o["hidden_columns"])
        self._last = 0.0  # refresh now

    def tick(self, visible: bool) -> None:
        now = time.monotonic()
        if now - self._last < self.opts["refresh_s"]:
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
        rows = list(snap.items())
        if self.opts["hide_ok"]:
            rows = [kv for kv in rows if kv[1]["state"] != "ok"]
        order = {"sustainer": 0, "booster": 1, "ground": 2}
        sort = self.opts["sort"]
        if sort == "vehicle":
            rows.sort(key=lambda kv: order.get(kv[1].get("vehicle") or "", 3))
        elif sort == "name":
            rows.sort(key=lambda kv: kv[0])
        elif sort == "type":
            rows.sort(key=lambda kv: (kv[1]["type"], kv[0]))
        else:  # problems first
            rows.sort(key=lambda kv: (kv[1]["state"] == "ok", kv[0]))
        self.table.setRowCount(len(rows))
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
        clear.clicked.connect(self.text.clear)

        self.target = QComboBox()
        self.target.addItems([n for n in api.plugin_names() if api.accepts_raw(n)])
        self.eol = QComboBox()
        self.eol.addItems(["\\n", "\\r\\n", "none"])
        self.cmd = QLineEdit(placeholderText="raw command to send…")
        self.cmd.returnPressed.connect(self._send)
        send = QPushButton("Send")
        send.clicked.connect(self._send)
        self.send_bar = QWidget()
        bottom = QHBoxLayout(self.send_bar)
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.addWidget(QLabel("Send to"))
        bottom.addWidget(self.target)
        bottom.addWidget(self.cmd, 1)
        bottom.addWidget(self.eol)
        bottom.addWidget(send)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.text)
        lay.addWidget(self.send_bar)
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("max_lines", "Lines kept", 5000, minimum=100, maximum=1_000_000,
                tip="Older lines are dropped from the view (all data is still recorded)"),
            Opt("max_lines_per_tick", "Max new lines per refresh", 400, minimum=10, maximum=100_000,
                tip="Above this, a refresh shows only the newest lines (keeps the UI responsive)"),
            Opt("timestamps", "Show timestamps", True),
            Opt("wrap", "Wrap long lines", False),
            Opt("font_pt", "Font size (pt)", 12, minimum=6, maximum=40),
            Opt("show_send", "Show raw command bar", True),
        ]

    def apply_options(self) -> None:
        o = self.opts
        self.text.setMaximumBlockCount(o["max_lines"])
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth if o["wrap"]
                                  else QPlainTextEdit.LineWrapMode.NoWrap)
        f = QFont(MONO)
        f.setPointSize(o["font_pt"])
        self.text.setFont(f)
        self.send_bar.setVisible(o["show_send"])
        self.MAX_LINES_PER_TICK = o["max_lines_per_tick"]

    def save_state(self) -> dict[str, Any]:
        return {**super().save_state(), "source": self.src.currentText(),
                "filter": self.filter.text(), "target": self.target.currentText(),
                "eol": self.eol.currentText()}

    def restore_state(self, state: dict[str, Any]) -> None:
        super().restore_state(state)
        for combo, key in ((self.src, "source"), (self.target, "target"), (self.eol, "eol")):
            i = combo.findText(str(state.get(key, "")))
            if i >= 0:
                combo.setCurrentIndex(i)
        self.filter.setText(str(state.get("filter", "")))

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
            if self.opts["timestamps"]:
                line = time.strftime("%H:%M:%S", time.localtime(m.t_wall)) + " " + line
            lines.append(line)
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
