"""PySide6 main window: a header bar plus dockable panels.

Every panel lives in a :class:`QDockWidget`, so it can be popped out into its
own window (drag the title bar out, double-click it, or use its float button),
docked on any side, split, stacked as tabs (drop it onto another panel), or
closed and reopened from the *View* menu. The arrangement is saved on exit
and restored on the next start; *View → Layout* has presets and a reset.
"""

from __future__ import annotations

import base64
import json
import logging
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QFrame,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QTabBar,
    QTabWidget,
    QToolBar,
    QWidget,
)

from ..api import StationAPI
from . import setups, theme
from .gc_guard import MainThreadGC
from .header import HeaderBar
from .options import OptionsDialog
from .panel_devices import DevicesPanel
from .panel_poll import PollPanel
from .panel_recovery import RecoveryPanel
from .panel_sim import SimPanel
from .panel_sky import SkyPanel
from .panel_stream import StreamPanel
from .panels import (
    VEHICLE_COLORS,
    DebugPanel,
    HealthPanel,
    Panel,
    RadiosPanel,
    TelemetryPanel,
    TrackerPanel,
    VideoPanel,
)
from .panels_flight import AttitudePanel, GaugesPanel, MapPanel, TimelinePanel

#: Panels available in the window, in menu order. Add your own Panel subclass here.
PANELS: list[type[Panel]] = [TelemetryPanel, TrackerPanel, RadiosPanel, VideoPanel, StreamPanel,
                             HealthPanel, DebugPanel, MapPanel, AttitudePanel, GaugesPanel,
                             TimelinePanel, SkyPanel, RecoveryPanel, PollPanel, SimPanel, DevicesPanel]

#: Bump when the set/meaning of panels changes so stale saved layouts are ignored.
LAYOUT_VERSION = 7
SETTINGS_ORG, SETTINGS_APP = "Helios", "GroundStation"
log = logging.getLogger(__name__)

L, T = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.TopDockWidgetArea


class MainWindow(QMainWindow):
    def __init__(self, api: StationAPI, settings: QSettings | None = None,
                 restore_layout: bool = True):
        super().__init__()
        self.api = api
        self.settings = settings or QSettings(SETTINGS_ORG, SETTINGS_APP)
        self.setWindowTitle(f"{api.station_name}")
        self.resize(1600, 950)
        self.setDockOptions(QMainWindow.DockOption.AllowTabbedDocks
                            | QMainWindow.DockOption.AllowNestedDocks
                            | QMainWindow.DockOption.AnimatedDocks
                            | QMainWindow.DockOption.GroupedDragging)
        self.setTabPosition(Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North)
        self.setDockNestingEnabled(True)
        # Docks fill the whole window: no fixed central widget.
        filler = QWidget()
        filler.setMaximumSize(0, 0)
        self.setCentralWidget(filler)

        ui = api.ui_settings
        VEHICLE_COLORS.update(sustainer=getattr(ui, "sustainer_color", VEHICLE_COLORS["sustainer"]),
                              booster=getattr(ui, "booster_color", VEHICLE_COLORS["booster"]))
        saved_units = self.settings.value("window/units")
        if saved_units in ("imperial", "metric"):
            ui.units = saved_units
        self.set_theme(self.settings.value("window/theme") or None, save=False)
        self._build_header()

        self.panels = [cls(api) for cls in PANELS]
        self.health = next(p for p in self.panels if isinstance(p, HealthPanel))
        for p in self.panels:
            if isinstance(p, DevicesPanel):
                p.attach_settings(self.settings)  # device presets live with the window settings
        self.docks: dict[type[Panel], QDockWidget] = {}
        for p in self.panels:
            d = QDockWidget(p.title, self)
            d.setObjectName(f"dock_{type(p).__name__}")  # key for save/restoreState
            d.setWidget(scrollable(p))
            d.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable
                          | QDockWidget.DockWidgetFeature.DockWidgetMovable
                          | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
            # macOS hides floating tool windows when the app loses focus; on a
            # multi-monitor ground station they must stay up.
            d.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
            # Right-click a title bar (or empty panel space) for that panel's options.
            d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            d.customContextMenuRequested.connect(lambda pos, d=d, p=p: self._dock_menu(d, p, pos))
            self.docks[type(p)] = d

        self._base_font_pt = self.font().pointSize()
        self._font_override: int | None = None
        ui = api.ui_settings
        self.setups = setups.SetupStore(self.settings, getattr(ui, "setups_dir", None))

        self._wire_header()
        self._build_menus()
        self.layout_dashboard()
        restored = self.restore_layout() if restore_layout else False
        default_setup = getattr(ui, "default_setup", None)
        if not restored and default_setup:
            self.load_named_setup(default_setup)
        self.statusBar().showMessage(f"Recording to {api.session_dir}   ·   "
                                     "drag panel titles to rearrange, double-click to pop out")

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(max(1, int(1000 / api.ui_settings.tick_hz)))
        self.tick_cost_ms = 0.0
        self._last_prune = 0.0

    # ------------------------------------------------------------------ header
    def _build_header(self) -> None:
        bar = QToolBar("Header")
        bar.setObjectName("header")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.setStyleSheet("QToolBar { border: none; padding: 0; spacing: 0; }")
        self.header = HeaderBar(self.api)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bar.addWidget(self.header)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

    def _wire_header(self) -> None:
        by_type = {type(p): p for p in self.panels}
        self.header.on_click = {
            "clock": lambda: self.show_panel(by_type[TimelinePanel]),
            "go": lambda: self.show_panel(self.health),
            "stage": lambda: self.show_panel(by_type[AttitudePanel]),
        }

    # ------------------------------------------------------------------ theme
    def set_theme(self, name: str | None, save: bool = True) -> None:
        """Apply a colour theme (``None`` = the configured ``ui.theme``)."""
        chosen = name or getattr(self.api.ui_settings, "theme", "dark")
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, chosen)
        if save:
            if name:
                self.settings.setValue("window/theme", name)
            else:
                self.settings.remove("window/theme")
        for p in getattr(self, "panels", []):
            p.on_theme()
            p.update()
        if hasattr(self, "header"):
            self.header.update()

    @property
    def theme_name(self) -> str:
        return theme.current().name

    def set_units(self, units: str, save: bool = True) -> None:
        """Switch display units (``imperial``/``metric``) everywhere; recordings stay SI."""
        if units not in ("imperial", "metric"):
            return
        self.api.ui_settings.units = units
        if save:
            self.settings.setValue("window/units", units)
        for p in self.panels:
            p.on_units()

    # ------------------------------------------------------------------- menus
    def _build_menus(self) -> None:
        view = self.menuBar().addMenu("&View")
        for i, p in enumerate(self.panels):
            act = self.docks[type(p)].toggleViewAction()
            if i < 9:
                act.setShortcut(QKeySequence(f"Ctrl+{i + 1}"))
            view.addAction(act)
        view.addSeparator()
        opts = view.addMenu("Panel options")
        for p in self.panels:
            self._action(opts, f"{p.title}…", lambda _=False, p=p: self.open_options(p))
        view.addSeparator()
        self._action(view, "Show all panels", self.show_all)
        self._action(view, "Dock all floating panels", self.dock_all)
        view.addSeparator()
        self._action(view, "Larger text", lambda: self.set_font_pt(self.font_pt + 1), "Ctrl+=")
        self._action(view, "Smaller text", lambda: self.set_font_pt(self.font_pt - 1), "Ctrl+-")
        self._action(view, "Default text size", lambda: self.set_font_pt(None), "Ctrl+0")
        view.addSeparator()
        th = view.addMenu("Theme")
        for name, label in (("dark", "Dark (mission control)"), ("light", "Light"),
                            ("sunlight", "Sunlight (high contrast, outdoors)")):
            a = self._action(th, label, lambda name=name: self.set_theme(name))
            a.setCheckable(True)
            a.setData(name)
        th.aboutToShow.connect(lambda th=th: [a.setChecked(a.data() == self.theme_name)
                                              for a in th.actions()])
        un = view.addMenu("Units")
        for name, label in (("imperial", "Imperial (ft, mph, mi)"), ("metric", "Metric (m, km/h, km)")):
            a = self._action(un, label, lambda name=name: self.set_units(name))
            a.setCheckable(True)
            a.setData(name)
        un.aboutToShow.connect(lambda un=un: [a.setChecked(a.data() == self.api.ui_settings.units)
                                              for a in un.actions()])

        self.setups_menu = self.menuBar().addMenu("&Setups")
        self.setups_menu.aboutToShow.connect(self._fill_setups_menu)
        self._fill_setups_menu()

    def _action(self, menu: QMenu, text: str, fn: Callable[[], Any], shortcut: str = "") -> QAction:
        a = QAction(text, self)
        a.triggered.connect(lambda _=False: fn())
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        menu.addAction(a)
        return a

    def _fill_setups_menu(self) -> None:
        m = self.setups_menu
        m.clear()
        m.addSection("Built-in layouts")
        for name, fn in self.presets().items():
            self._action(m, name, fn)
        mine = self.setups.names()
        if mine:
            m.addSection("My setups")
            for n in mine:
                self._action(m, n, lambda n=n: self.load_named_setup(n))
        shared = self.setups.shared()
        if shared:
            m.addSection(f"Shared ({self.setups.shared_dir})")
            for n, path in shared.items():
                self._action(m, n, lambda path=path: self.load_setup_file(path))
        m.addSeparator()
        self._action(m, "Save current setup as…", self._save_setup_dialog, "Ctrl+Shift+S")
        if mine:
            dele = m.addMenu("Delete setup")
            for n in mine:
                self._action(dele, n, lambda n=n: self._delete_setup(n))
        self._action(m, "Export current setup to file…", self._export_dialog)
        self._action(m, "Import setup from file…", self._import_dialog)
        m.addSeparator()
        self._action(m, "Reset everything to defaults", self.reset_to_defaults)

    def _dock_menu(self, dock: QDockWidget, panel: Panel, pos: Any) -> None:
        m = QMenu(dock)
        self._action(m, f"{panel.title} options…", lambda: self.open_options(panel))
        self._action(m, "Dock" if dock.isFloating() else "Pop out",
                     lambda: dock.setFloating(not dock.isFloating()))
        self._action(m, "Close", dock.close)
        m.exec(dock.mapToGlobal(pos))

    # ----------------------------------------------------------------- layouts
    def _place(self, placements: list[tuple[type[Panel], Qt.DockWidgetArea]]) -> None:
        for d in self.docks.values():
            d.setFloating(False)
            self.removeDockWidget(d)  # note: this also hides the dock
        for cls, area in placements:
            d = self.docks[cls]
            self.addDockWidget(area, d)
            d.show()

    def _split(self, first: type[Panel], second: type[Panel], orient: Qt.Orientation) -> None:
        self.docks[second].show()  # Qt ignores splits/tabs involving hidden docks
        self.splitDockWidget(self.docks[first], self.docks[second], orient)

    def _tab(self, onto: type[Panel], other: type[Panel]) -> None:
        self.docks[other].show()
        self.tabifyDockWidget(self.docks[onto], self.docks[other])

    def layout_dashboard(self) -> None:
        """Trackers (+Health) beside Video (+Radios, Stream) on top; Telemetry (+Debug) below."""
        V, H = Qt.Orientation.Vertical, Qt.Orientation.Horizontal
        self._place([(TrackerPanel, T)])
        self._split(TrackerPanel, TelemetryPanel, V)
        self._split(TrackerPanel, VideoPanel, H)
        self._tab(TrackerPanel, HealthPanel)
        self._tab(VideoPanel, RadiosPanel)
        self._tab(VideoPanel, StreamPanel)
        self._tab(TelemetryPanel, DebugPanel)
        self._tab(TrackerPanel, AttitudePanel)
        self._tab(VideoPanel, MapPanel)
        self._tab(TelemetryPanel, GaugesPanel)
        self._tab(TelemetryPanel, TimelinePanel)
        self._tab(TrackerPanel, SkyPanel)
        self._tab(TelemetryPanel, RecoveryPanel)
        self._tab(TrackerPanel, PollPanel)
        self._tab(TelemetryPanel, SimPanel)
        self._tab(TrackerPanel, DevicesPanel)
        d = self.docks
        for cls in (TrackerPanel, VideoPanel, TelemetryPanel):
            d[cls].raise_()
        self.resizeDocks([d[TrackerPanel], d[VideoPanel]], [1000, 650], H)
        self.resizeDocks([d[TrackerPanel], d[TelemetryPanel]], [380, 570], V)

    def layout_tabs(self) -> None:
        """Every panel stacked as tabs, like the original single-tab window."""
        first = type(self.panels[0])
        self._place([(first, L)])
        for p in self.panels[1:]:
            self._tab(first, type(p))
        self.docks[first].raise_()

    def layout_flight(self) -> None:
        """Map + timeline on the left; attitude over gauges on the right. For watching a flight."""
        V, H = Qt.Orientation.Vertical, Qt.Orientation.Horizontal
        self._place([(MapPanel, L)])
        self._split(MapPanel, AttitudePanel, H)
        self._split(AttitudePanel, GaugesPanel, V)
        self._split(MapPanel, TimelinePanel, V)
        self._tab(MapPanel, VideoPanel)
        self._tab(MapPanel, TelemetryPanel)
        self._tab(AttitudePanel, TrackerPanel)
        self._tab(AttitudePanel, SkyPanel)
        self._tab(GaugesPanel, HealthPanel)
        self._tab(TimelinePanel, DebugPanel)
        self._tab(TimelinePanel, RadiosPanel)
        self._tab(TimelinePanel, StreamPanel)
        self._tab(TimelinePanel, RecoveryPanel)
        self._tab(TimelinePanel, PollPanel)
        self._tab(TimelinePanel, SimPanel)
        self._tab(TimelinePanel, DevicesPanel)
        d = self.docks
        for cls in (MapPanel, AttitudePanel, GaugesPanel, TimelinePanel):
            d[cls].raise_()
        self.resizeDocks([d[MapPanel], d[AttitudePanel]], [1000, 650], H)
        self.resizeDocks([d[MapPanel], d[TimelinePanel]], [700, 250], V)
        self.resizeDocks([d[AttitudePanel], d[GaugesPanel]], [480, 470], V)

    def layout_mission_control(self) -> None:
        """Gauges across the top; map, attitude and video in the middle; timeline below."""
        V, H = Qt.Orientation.Vertical, Qt.Orientation.Horizontal
        self._place([(GaugesPanel, T)])
        self._split(GaugesPanel, MapPanel, V)
        self._split(MapPanel, AttitudePanel, H)
        self._split(AttitudePanel, VideoPanel, H)
        self._split(MapPanel, TimelinePanel, V)
        for other in (TelemetryPanel, TrackerPanel, SkyPanel, RecoveryPanel, PollPanel, HealthPanel,
                      DebugPanel, RadiosPanel, StreamPanel, SimPanel, DevicesPanel):
            self._tab(TimelinePanel, other)
        d = self.docks
        for cls in (GaugesPanel, MapPanel, AttitudePanel, VideoPanel, TimelinePanel):
            d[cls].raise_()
        self.resizeDocks([d[GaugesPanel], d[MapPanel], d[TimelinePanel]], [260, 480, 220], V)
        self.resizeDocks([d[MapPanel], d[AttitudePanel], d[VideoPanel]], [700, 420, 520], H)

    def layout_preflight(self) -> None:
        """Health on top; radios, trackers and the debug console below. For pad checks."""
        V, H = Qt.Orientation.Vertical, Qt.Orientation.Horizontal
        self._place([(HealthPanel, T)])
        self._split(HealthPanel, RadiosPanel, V)
        self._split(RadiosPanel, TrackerPanel, H)
        self._split(TrackerPanel, DebugPanel, H)
        self._tab(TrackerPanel, SkyPanel)
        self._tab(HealthPanel, PollPanel)
        self._tab(HealthPanel, DevicesPanel)
        self._tab(HealthPanel, TelemetryPanel)
        self._tab(DebugPanel, VideoPanel)
        self._tab(DebugPanel, StreamPanel)
        self._tab(DebugPanel, SimPanel)
        d = self.docks
        for cls in (HealthPanel, RadiosPanel, TrackerPanel, DebugPanel):
            d[cls].raise_()
        self.resizeDocks([d[HealthPanel], d[RadiosPanel]], [420, 500], V)
        self.resizeDocks([d[RadiosPanel], d[TrackerPanel], d[DebugPanel]], [450, 550, 600], H)

    def presets(self) -> dict[str, Callable[[], None]]:
        """Built-in arrangements (panel options are left as they are)."""
        return {"Dashboard (default)": self.layout_dashboard,
                "Flight: map, attitude, gauges": self.layout_flight,
                "Mission control": self.layout_mission_control,
                "Preflight: health and links": self.layout_preflight,
                "Tabs: one panel at a time": self.layout_tabs}

    def show_all(self) -> None:
        for d in self.docks.values():
            d.show()

    def dock_all(self) -> None:
        for d in self.docks.values():
            d.setFloating(False)

    @staticmethod
    def panel_visible(panel: Panel) -> bool:
        """On screen right now: shown, and not a background tab (those still report
        ``isVisible()`` but have an empty visible region)."""
        return panel.isVisible() and not panel.visibleRegion().isEmpty()

    def show_panel(self, panel: Panel) -> None:
        """Make ``panel`` visible and bring its tab to the front."""
        d = self.docks[type(panel)]
        d.show()
        d.raise_()

    # ----------------------------------------------------------- persistence
    def save_layout(self) -> None:
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/state", self.saveState(LAYOUT_VERSION))
        self.settings.setValue("window/font_pt", self._font_override or 0)
        for p in self.panels:
            state = p.save_state()
            if state is not None:
                self.settings.setValue(f"panels/{type(p).__name__}", json.dumps(state))

    def restore_layout(self) -> bool:
        """Restore panel settings (e.g. graph choices) and the dock arrangement.
        Returns whether the arrangement was restored."""
        self.set_font_pt(int(self.settings.value("window/font_pt", 0) or 0) or None)
        for p in self.panels:
            raw = self.settings.value(f"panels/{type(p).__name__}")
            if raw:
                try:
                    p.restore_state(json.loads(raw))
                except Exception:  # noqa: BLE001 - stale/corrupt settings must not block startup
                    log.warning("ignoring saved settings for %s", p.title, exc_info=True)
        geo = self.settings.value("window/geometry")
        state = self.settings.value("window/state")
        if isinstance(geo, QByteArray | bytes):
            self.restoreGeometry(geo)
        if isinstance(state, QByteArray | bytes):
            return bool(self.restoreState(state, LAYOUT_VERSION))
        return False

    # ----------------------------------------------------------------- setups
    def capture_setup(self, name: str) -> dict[str, Any]:
        """Everything about the current UI as a portable setup document."""
        state = base64.b64encode(bytes(self.saveState(LAYOUT_VERSION))).decode()
        panels = {type(p).__name__: p.save_state() for p in self.panels}
        return setups.new_setup(name, state, LAYOUT_VERSION, panels, self._font_override)

    def apply_setup(self, doc: dict[str, Any]) -> list[str]:
        """Apply a setup; returns warnings (parts that could not be applied)."""
        warnings: list[str] = []
        doc = setups.validate(doc)
        for p in self.panels:
            st = doc["panels"].get(type(p).__name__)
            if st is None:
                continue
            try:
                p.restore_state(st)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"{p.title}: {e}")
        self.set_font_pt(doc.get("font_pt"))
        ok = False
        if doc.get("layout_version") == LAYOUT_VERSION and doc.get("window_state"):
            try:
                ok = self.restoreState(QByteArray(base64.b64decode(doc["window_state"])),
                                       LAYOUT_VERSION)
            except ValueError:
                ok = False
        if not ok:
            self.layout_dashboard()
            warnings.append("window arrangement is from another version: using Dashboard")
        return warnings

    def _report(self, what: str, warnings: list[str]) -> None:
        msg = what + (f"  (warnings: {'; '.join(warnings)})" if warnings else "")
        self.statusBar().showMessage(msg, 10000)
        if warnings:
            log.warning("%s", msg)

    def load_named_setup(self, name: str) -> None:
        try:
            self._report(f"Loaded setup '{name}'", self.apply_setup(self.setups.find(name)))
        except setups.SetupError as e:
            self._error("Load setup", str(e))

    def load_setup_file(self, path: str | Path) -> None:
        try:
            doc = setups.read_file(path)
            self._report(f"Loaded setup '{doc.get('name', path)}'", self.apply_setup(doc))
        except setups.SetupError as e:
            self._error("Load setup", str(e))

    def save_named_setup(self, name: str) -> None:
        self.setups.save(self.capture_setup(name))
        self._report(f"Saved setup '{name}'", [])

    def _save_setup_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "Save setup", "Name for this setup:")
        name = name.strip()
        if not ok or not name:
            return
        if self.setups.exists(name) and not self._confirm("Save setup",
                                                          f"Replace the existing setup '{name}'?"):
            return
        self.save_named_setup(name)

    def _delete_setup(self, name: str) -> None:
        if self._confirm("Delete setup", f"Delete setup '{name}'?"):
            self.setups.delete(name)

    def _confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes

    def export_setup(self, path: str | Path, name: str | None = None) -> None:
        setups.write_file(path, self.capture_setup(name or Path(path).stem))

    def _export_dialog(self) -> None:
        start = str(self.setups.shared_dir or "")
        path, _ = QFileDialog.getSaveFileName(self, "Export setup", start, "Setup (*.json)")
        if path:
            if not path.endswith(".json"):
                path += ".json"
            self.export_setup(path)
            self._report(f"Exported setup to {path}", [])

    def _import_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import setup", str(self.setups.shared_dir or ""),
                                              "Setup (*.json)")
        if not path:
            return
        try:
            doc = setups.read_file(path)
        except setups.SetupError as e:
            self._error("Import setup", str(e))
            return
        self.setups.save(doc)  # now in My setups
        self._report(f"Imported setup '{doc['name']}'", self.apply_setup(doc))

    def _error(self, title: str, text: str) -> None:
        log.warning("%s: %s", title, text)
        QMessageBox.warning(self, title, text)

    def reset_to_defaults(self) -> None:
        """Every panel's options back to defaults (config overrides included), Dashboard layout."""
        for p in self.panels:
            p.restore_state({})
        self.set_font_pt(None)
        self.layout_dashboard()
        self._report("Reset to defaults", [])

    # ----------------------------------------------------------- options/font
    def open_options(self, panel: Panel) -> OptionsDialog | None:
        if not panel.options():
            QMessageBox.information(self, panel.title, "This panel has no options.")
            return None
        # "Restore defaults" honours the config's ui_settings.panels overrides.
        dlg = OptionsDialog(panel.title, panel.options(), panel.opts, panel.set_options, self,
                            defaults=panel.default_options())
        dlg.show()
        return dlg

    @property
    def font_pt(self) -> int:
        return self._font_override or self._base_font_pt

    def set_font_pt(self, pt: int | None) -> None:
        """Window-wide text size; ``None`` = system default."""
        self._font_override = None if pt is None else max(6, min(48, int(pt)))
        f = self.font()
        f.setPointSize(self.font_pt)
        self.setFont(f)
        for d in self.docks.values():  # floating docks are separate windows
            d.setFont(f)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self.save_layout()
        super().closeEvent(event)

    # -------------------------------------------------------------------- tick
    def _tick(self) -> None:
        t0 = time.perf_counter()
        for p in self.panels:
            try:
                # Hidden panels (closed, or a background tab) still drain their
                # data but skip rendering. Floating windows count as visible.
                p.tick(self.panel_visible(p))
            except Exception as e:  # noqa: BLE001 - one broken panel must not freeze the UI
                self.statusBar().showMessage(f"{p.title} panel error: {e}", 5000)
        self.header.tick(self.health.go, self.health.banner.text())
        now = time.monotonic()
        if now - self._last_prune >= 0.5:
            self._last_prune = now
            self.prune_tab_bars()
        self.tick_cost_ms = (time.perf_counter() - t0) * 1000

    def prune_tab_bars(self) -> int:
        """Hide stale dock tab bars; returns how many were hidden.

        After docks are re-arranged (switching layouts, restoring a setup) Qt can
        leave old tab bars from intermediate tab groups visible on top of the
        real ones. A bar is real if its tabs are exactly one current tab group;
        for duplicates, the newest bar is the live one.
        """
        groups = set()
        for d in self.docks.values():
            if d.isVisible() and not d.isFloating():
                tabs = self.tabifiedDockWidgets(d)
                if tabs:
                    groups.add(frozenset([d.windowTitle()] + [t.windowTitle() for t in tabs]))
        seen: set[frozenset[str]] = set()
        hidden = 0
        for tb in reversed(self.findChildren(QTabBar, options=Qt.FindChildOption.FindDirectChildrenOnly)):
            key = frozenset(tb.tabText(i) for i in range(tb.count()))
            if tb.isVisible() and (key not in groups or key in seen):
                tb.hide()
                hidden += 1
            seen.add(key)
        return hidden


def scrollable(panel: Panel) -> QScrollArea:
    """Host a panel so a small dock scrolls it instead of forcing the window wider.

    Without this, the sum of every docked panel's minimum size becomes the
    window's minimum, which can exceed a laptop screen.
    """
    area = QScrollArea()
    area.setWidget(panel)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setMinimumSize(160, 90)
    return area


def dark_palette(app: QApplication) -> None:
    """Back-compat alias: apply the dark theme."""
    theme.apply(app, "dark")


def run(api: StationAPI) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    theme.apply(app, getattr(api.ui_settings, "theme", "dark"))
    win = MainWindow(api)
    win.show()
    # Garbage collection only on this thread: see gc_guard (avoids a PySide deadlock).
    collector = MainThreadGC()
    collector.start()
    app.aboutToQuit.connect(collector.stop)
    # Ctrl+C / SIGTERM close the window cleanly. Python only runs signal
    # handlers between bytecodes; the panel timer guarantees that happens.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: app.quit())
    return app.exec()
