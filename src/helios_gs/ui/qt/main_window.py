"""PySide6 main window: a header bar plus dockable panels.

Every panel lives in a :class:`QDockWidget`, so it can be popped out into its
own window (drag the title bar out, double-click it, or use its float button),
docked on any side, split, stacked as tabs (drop it onto another panel), or
closed and reopened from the *View* menu. The arrangement is saved on exit
and restored on the next start; *View → Layout* has presets and a reset.
"""

from __future__ import annotations

import json
import logging
import signal
import sys
import time
from collections.abc import Callable

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QLabel,
    QMainWindow,
    QSizePolicy,
    QTabWidget,
    QToolBar,
    QWidget,
)

from ..api import StationAPI
from .panels import (
    DebugPanel,
    HealthPanel,
    Panel,
    RadiosPanel,
    StreamPanel,
    TelemetryPanel,
    TrackerPanel,
    VideoPanel,
)

#: Panels available in the window, in menu order. Add your own Panel subclass here.
PANELS: list[type[Panel]] = [TelemetryPanel, TrackerPanel, RadiosPanel, VideoPanel, StreamPanel,
                             HealthPanel, DebugPanel]

#: Bump when the set/meaning of panels changes so stale saved layouts are ignored.
LAYOUT_VERSION = 2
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

        self._build_header()

        self.panels = [cls(api) for cls in PANELS]
        self.health = next(p for p in self.panels if isinstance(p, HealthPanel))
        self.docks: dict[type[Panel], QDockWidget] = {}
        for p in self.panels:
            d = QDockWidget(p.title, self)
            d.setObjectName(f"dock_{type(p).__name__}")  # key for save/restoreState
            d.setWidget(p)
            d.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable
                          | QDockWidget.DockWidgetFeature.DockWidgetMovable
                          | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
            # macOS hides floating tool windows when the app loses focus; on a
            # multi-monitor ground station they must stay up.
            d.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
            self.docks[type(p)] = d

        self._build_menus()
        self.layout_dashboard()
        if restore_layout:
            self.restore_layout()
        self.statusBar().showMessage(f"Recording to {api.session_dir}   ·   "
                                     "drag panel titles to rearrange, double-click to pop out")

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(max(1, int(1000 / api.ui_settings.tick_hz)))
        self.tick_cost_ms = 0.0

    # ------------------------------------------------------------------ header
    def _build_header(self) -> None:
        big = QFont()
        big.setPointSize(14)
        big.setBold(True)
        bar = QToolBar("Header")
        bar.setObjectName("header")
        bar.setMovable(False)
        bar.setFloatable(False)
        title = QLabel(f"  {self.api.station_name}")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.go = QLabel()
        self.clock = QLabel()
        for w in (title, self.go, self.clock):
            w.setFont(big)
        bar.addWidget(title)
        bar.addWidget(spacer)
        bar.addWidget(self.go)
        bar.addWidget(QLabel("     "))
        bar.addWidget(self.clock)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

    # ------------------------------------------------------------------- menus
    def _build_menus(self) -> None:
        view = self.menuBar().addMenu("&View")
        for i, p in enumerate(self.panels):
            act = self.docks[type(p)].toggleViewAction()
            if i < 9:
                act.setShortcut(QKeySequence(f"Ctrl+{i + 1}"))
            view.addAction(act)
        view.addSeparator()
        layout = view.addMenu("Layout")
        presets: list[tuple[str, Callable[[], None]]] = [
            ("Dashboard (many panels at once)", self.layout_dashboard),
            ("Tabs (one panel at a time)", self.layout_tabs),
        ]
        for name, fn in presets:
            a = QAction(name, self)
            a.triggered.connect(fn)
            layout.addAction(a)
        layout.addSeparator()
        a = QAction("Show all panels", self)
        a.triggered.connect(self.show_all)
        layout.addAction(a)
        a = QAction("Dock all floating panels", self)
        a.triggered.connect(self.dock_all)
        layout.addAction(a)
        a = QAction("Save layout now", self)
        a.triggered.connect(self.save_layout)
        layout.addAction(a)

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
        d = self.docks
        for cls in (TrackerPanel, VideoPanel, TelemetryPanel):
            d[cls].raise_()
        self.resizeDocks([d[TrackerPanel], d[VideoPanel]], [1000, 650], H)
        self.resizeDocks([d[TrackerPanel], d[TelemetryPanel]], [330, 620], V)

    def layout_tabs(self) -> None:
        """Every panel stacked as tabs, like the original single-tab window."""
        first = type(self.panels[0])
        self._place([(first, L)])
        for p in self.panels[1:]:
            self._tab(first, type(p))
        self.docks[first].raise_()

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
        for p in self.panels:
            state = p.save_state()
            if state is not None:
                self.settings.setValue(f"panels/{type(p).__name__}", json.dumps(state))

    def restore_layout(self) -> bool:
        """Restore panel settings (e.g. graph choices) and the dock arrangement.
        Returns whether the arrangement was restored."""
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
        self.clock.setText(time.strftime("%H:%M:%S local  ") + time.strftime("%H:%M:%SZ  ",
                                                                             time.gmtime()))
        go = self.health.go
        self.go.setText("GO" if go else "NO-GO")
        self.go.setStyleSheet(f"color:{'#4caf50' if go else '#ef5350'}")
        self.tick_cost_ms = (time.perf_counter() - t0) * 1000


def dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    base, text = QColor(30, 33, 38), QColor(225, 228, 232)
    for role, color in [
        (QPalette.ColorRole.Window, QColor(40, 44, 52)),
        (QPalette.ColorRole.WindowText, text),
        (QPalette.ColorRole.Base, base),
        (QPalette.ColorRole.AlternateBase, QColor(45, 49, 58)),
        (QPalette.ColorRole.Text, text),
        (QPalette.ColorRole.Button, QColor(52, 57, 66)),
        (QPalette.ColorRole.ButtonText, text),
        (QPalette.ColorRole.Highlight, QColor(42, 130, 218)),
        (QPalette.ColorRole.HighlightedText, QColor(255, 255, 255)),
        (QPalette.ColorRole.ToolTipBase, base),
        (QPalette.ColorRole.ToolTipText, text),
    ]:
        pal.setColor(role, color)
    app.setPalette(pal)


def run(api: StationAPI) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    dark_palette(app)
    win = MainWindow(api)
    win.show()
    # Ctrl+C / SIGTERM close the window cleanly. Python only runs signal
    # handlers between bytecodes; the panel timer guarantees that happens.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: app.quit())
    return app.exec()
