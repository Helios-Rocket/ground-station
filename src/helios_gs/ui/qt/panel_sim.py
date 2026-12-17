"""Sim panel: restart, pause, speed up or scrub the simulated flight.

Only affects ``sim://`` devices (rehearsals and testing); with real radios the
panel just says so. Drag or click the bar to jump to any time, or use the
event buttons to land a few seconds before liftoff, apogee, main... Jumping
resets the flight events, milestones and flight report and points the
mission clock at the simulated liftoff, so every display replays cleanly.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .options import Opt
from .panels import Panel

SPEEDS = (0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0)
#: (event key, button text); first one present in the plan wins per button.
JUMPS = (("liftoff", "Liftoff"), ("burnout", "Burnout"), ("separation", "Separation"),
         ("ignition", "Stage 2"), ("apogee", "Apogee"), ("main", "Main"), ("landing", "Landing"),
         ("booster_landing", "Booster lands"))
SHORT = {"liftoff": "L", "burnout": "BO", "separation": "SEP", "ignition": "IGN", "burnout2": "BO2",
         "apogee": "APO", "main": "MAIN", "landing": "LAND", "booster_landing": "B·LAND"}
PHASE_COLORS = {"pad": "#78909c", "boost": "#ef5350", "coast": "#42a5f5", "drogue": "#ab47bc",
                "main": "#66bb6a", "landed": "#8d6e63"}


def fmt_t(t_flight: float) -> str:
    """``T-12.0`` / ``T+1:23.4``."""
    sign = "-" if t_flight < 0 else "+"
    a = abs(t_flight)
    if a >= 60:
        return f"T{sign}{int(a // 60)}:{a % 60:04.1f}"
    return f"T{sign}{a:.1f}"


class ScrubBar(QWidget):
    """Timeline of one simulated loop: event marks, a playhead, click/drag to seek."""

    #: Seconds after liftoff the user picked (on release).
    seek = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.info: dict[str, Any] | None = None
        self.drag_t: float | None = None
        self.label_pt = 9
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(False)

    # ------------------------------------------------------------ geometry
    def _span(self) -> tuple[float, float]:
        i = self.info or {"pad_s": 10.0, "period": 60.0}
        return -i["pad_s"], i["period"] - i["pad_s"]

    def _x(self, t: float) -> float:
        lo, hi = self._span()
        w = max(1.0, self.width() - 20.0)
        return 10.0 + (t - lo) / max(1e-6, hi - lo) * w

    def t_at(self, x: float) -> float:
        lo, hi = self._span()
        w = max(1.0, self.width() - 20.0)
        return lo + min(1.0, max(0.0, (x - 10.0) / w)) * (hi - lo)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self.info and e.button() == Qt.MouseButton.LeftButton:
            self.drag_t = self.t_at(e.position().x())
            self.update()

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self.drag_t is not None:
            self.drag_t = self.t_at(e.position().x())
            self.update()

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self.drag_t is not None:
            t = self.t_at(e.position().x())
            self.drag_t = None
            self.seek.emit(t)
            self.update()

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        fg = pal.windowText().color()
        h = self.height()
        bar_y, bar_h = 8.0, 14.0
        info = self.info
        lo, hi = self._span()
        if not info:
            p.setPen(fg)
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "no simulated flight")
            return
        ev = info["events"]
        # phase bands: pad | powered/coast | descent | landed
        bands = [(lo, 0.0, "pad"), (0.0, ev.get("apogee", 0.0), "coast"),
                 (ev.get("apogee", 0.0), ev.get("main", 0.0), "drogue"),
                 (ev.get("main", 0.0), ev.get("landing", 0.0), "main"),
                 (ev.get("landing", 0.0), hi, "landed")]
        for a, b, ph in bands:
            if b > a:
                c = QColor(PHASE_COLORS[ph])
                c.setAlpha(110)
                p.fillRect(QRectF(self._x(a), bar_y, self._x(b) - self._x(a), bar_h), c)
        burns = [(0.0, ev.get("burnout", 0.0))]
        if "ignition" in ev and "burnout2" in ev:
            burns.append((ev["ignition"], ev["burnout2"]))
        for a, b in burns:
            p.fillRect(QRectF(self._x(a), bar_y, max(2.0, self._x(b) - self._x(a)), bar_h),
                       QColor(PHASE_COLORS["boost"]))
        # elapsed part
        cur = info["t_flight"]
        p.fillRect(QRectF(self._x(lo), bar_y + bar_h - 3, self._x(cur) - self._x(lo), 3),
                   QColor("#ffffff" if fg.lightness() > 128 else "#000000"))
        # event ticks + labels (skip ones that would overlap)
        f = QFont(self.font())
        f.setPointSize(self.label_pt)
        p.setFont(f)
        fm = p.fontMetrics()
        placed: list[tuple[float, float]] = []
        dim = QColor(fg)
        dim.setAlpha(170)
        for key, t in sorted(ev.items(), key=lambda kv: kv[1]):
            x = self._x(t)
            p.setPen(QPen(dim, 1))
            p.drawLine(QPointF(x, bar_y - 3), QPointF(x, bar_y + bar_h + 3))
            text = SHORT.get(key, key)
            w = fm.horizontalAdvance(text)
            x0 = min(max(0.0, x - w / 2), self.width() - w)
            if any(a - 3 < x0 + w and x0 < b + 3 for a, b in placed):
                continue
            placed.append((x0, x0 + w))
            p.drawText(QPointF(x0, bar_y + bar_h + 4 + fm.ascent()), text)
        # playhead (and drag preview)
        for t, color in ((cur, "#ffca28"), (self.drag_t, "#42a5f5")):
            if t is None:
                continue
            x = self._x(t)
            p.setPen(QPen(QColor(color), 3))
            p.drawLine(QPointF(x, 2), QPointF(x, bar_y + bar_h + 2))
        if self.drag_t is not None:
            text = fmt_t(self.drag_t)
            w = fm.horizontalAdvance(text) + 8
            x0 = min(max(0.0, self._x(self.drag_t) - w / 2), self.width() - w)
            r = QRectF(x0, h - fm.height() - 2, w, fm.height() + 2)
            p.fillRect(r, QColor("#42a5f5"))
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)


class SimPanel(Panel):
    """Transport controls for the simulated flight (restart, pause, speed, scrub)."""

    title = "Sim"

    def __init__(self, api: Any):
        super().__init__(api)
        self.info: dict[str, Any] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        self.restart = QPushButton("⏮ Restart")
        self.restart.setToolTip("Back to the start of the pad countdown")
        self.restart.clicked.connect(lambda: self._do("restart"))
        self.play = QPushButton("⏸ Pause")
        self.play.clicked.connect(self._toggle_pause)
        self.speed = QComboBox()
        for s in SPEEDS:
            self.speed.addItem(f"{s:g}×", s)
        self.speed.setToolTip("Simulation speed (radio packet rates stay the same)")
        self.speed.activated.connect(lambda _i: self._do("speed", self.speed.currentData()))
        top.addWidget(self.restart)
        top.addWidget(self.play)
        top.addWidget(QLabel("Speed"))
        top.addWidget(self.speed)
        top.addStretch()
        self.clock = QLabel("")
        self.clock.setStyleSheet("font-weight:800; font-family:monospace")
        top.addWidget(self.clock)
        lay.addLayout(top)

        self.bar = ScrubBar()
        self.bar.seek.connect(lambda t: self._do("seek", t))
        lay.addWidget(self.bar)

        self.jumps = QGridLayout()
        self.jump_buttons: dict[str, QPushButton] = {}
        for i, (key, text) in enumerate(JUMPS):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, k=key: self.jump_to(k))
            self.jump_buttons[key] = b
            self.jumps.addWidget(b, i // 4, i % 4)
        lay.addLayout(self.jumps)

        goto = QHBoxLayout()
        goto.addWidget(QLabel("Go to T"))
        self.goto_t = QDoubleSpinBox()
        self.goto_t.setRange(-3600, 3600)
        self.goto_t.setDecimals(1)
        self.goto_t.setSuffix(" s")
        self.goto_t.setToolTip("Seconds after liftoff (negative: on the pad)")
        goto.addWidget(self.goto_t)
        go = QPushButton("Go")
        go.clicked.connect(lambda: self._do("seek", self.goto_t.value()))
        goto.addWidget(go)
        goto.addStretch()
        lay.addLayout(goto)

        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:gray")
        lay.addWidget(self.note)
        lay.addStretch()
        self.controls: list[QWidget] = [self.restart, self.play, self.speed, self.bar, go,
                                        self.goto_t, *self.jump_buttons.values()]
        self.apply_options()
        self.refresh()

    def options(self) -> list[Opt]:
        return [Opt("lead_s", "Jump this long before an event (s)", 5.0, minimum=0.0, maximum=120.0),
                Opt("text_pt", "Clock text size (pt)", 14, minimum=7, maximum=48),
                Opt("label_pt", "Bar label size (pt)", 9, minimum=6, maximum=24)]

    def apply_options(self) -> None:
        f = self.clock.font()
        f.setPointSize(int(self.opts["text_pt"]))
        self.clock.setFont(f)
        self.bar.label_pt = int(self.opts["label_pt"])
        self.bar.setMinimumHeight(40 + 2 * self.bar.label_pt)
        self.bar.update()

    # ------------------------------------------------------------ actions
    def _do(self, action: str, value: float | None = None) -> None:
        self.api.sim_control(action, value)
        self.refresh()

    def _toggle_pause(self) -> None:
        if self.info:
            self._do("resume" if self.info["paused"] else "pause")

    def jump_to(self, key: str) -> None:
        """Seek to ``lead_s`` before the planned event ``key``."""
        if self.info and key in self.info["events"]:
            self._do("seek", self.info["events"][key] - float(self.opts["lead_s"]))

    # ------------------------------------------------------------ display
    def refresh(self) -> None:
        info = self.info = self.api.sim_info()
        on = info is not None
        for w in self.controls:
            w.setEnabled(on)
        self.bar.info = info
        self.bar.update()
        if not on:
            self.clock.setText("")
            self.note.setText("No simulated devices are running. This panel only drives sim:// "
                              "ports (rehearsals and testing).")
            return
        self.note.setText("")
        self.play.setText("▶ Play" if info["paused"] else "⏸ Pause")
        i = self.speed.findData(info["speed"])
        if i < 0:
            self.speed.addItem(f"{info['speed']:g}×", info["speed"])
            i = self.speed.count() - 1
        if self.speed.currentIndex() != i:
            self.speed.setCurrentIndex(i)
        for key, b in self.jump_buttons.items():
            b.setVisible(key in info["events"])
        state = "PAUSED · " if info["paused"] else ""
        self.clock.setText(f"{state}{fmt_t(info['t_flight'])}  {info['phase'].upper()}")

    def tick(self, visible: bool) -> None:
        if visible:
            self.refresh()
