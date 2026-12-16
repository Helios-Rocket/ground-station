"""PySide6 main window: header (GO/NO-GO, clock, session) + tabbed panels."""

from __future__ import annotations

import signal
import sys
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QTabWidget,
    QVBoxLayout,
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

#: Panels shown as tabs, in order. Add your own Panel subclass here.
PANELS: list[type[Panel]] = [TelemetryPanel, TrackerPanel, RadiosPanel, VideoPanel, StreamPanel,
                             HealthPanel, DebugPanel]


class MainWindow(QMainWindow):
    def __init__(self, api: StationAPI):
        super().__init__()
        self.api = api
        self.setWindowTitle(f"{api.station_name}")
        self.resize(1400, 900)

        self.clock = QLabel()
        self.go = QLabel()
        big = QFont()
        big.setPointSize(14)
        big.setBold(True)
        for lbl in (self.clock, self.go):
            lbl.setFont(big)
        header = QHBoxLayout()
        title = QLabel(api.station_name)
        title.setFont(big)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.go)
        header.addSpacing(20)
        header.addWidget(self.clock)

        self.tabs = QTabWidget()
        self.panels = [cls(api) for cls in PANELS]
        for p in self.panels:
            self.tabs.addTab(p, p.title)
        self.health = next(p for p in self.panels if isinstance(p, HealthPanel))

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.addLayout(header)
        lay.addWidget(self.tabs)
        self.setCentralWidget(central)
        self.statusBar().showMessage(f"Recording to {api.session_dir}")

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(max(1, int(1000 / api.ui_settings.tick_hz)))
        self.tick_cost_ms = 0.0

    def _tick(self) -> None:
        t0 = time.perf_counter()
        current = self.tabs.currentWidget()
        for p in self.panels:
            try:
                p.tick(p is current)
            except Exception as e:  # noqa: BLE001 - one broken panel must not freeze the UI
                self.statusBar().showMessage(f"{p.title} panel error: {e}", 5000)
        self.clock.setText(time.strftime("%H:%M:%S local  ") + time.strftime("%H:%M:%SZ",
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
