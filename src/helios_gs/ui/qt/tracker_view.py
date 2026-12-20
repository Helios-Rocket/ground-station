"""Where an antenna tracker points, drawn: a compass seen from above and the elevation from the side.

Compass (north up): the solid needle is where the tracker points now, the dashed one where it
was last told to point, the hollow ring the rocket (auto-aim), the triangle the pad. The red
notch on the rim is the pan servo's stop (its ±180°, opposite pan 0); the needle can never
cross it, it goes the long way round instead.

Side view (looking from the tracker's left, so the antenna faces right at 0°): 90° is straight
up, past 90° it leans back over the top. Ground below the horizon is shaded.
"""

from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

NOW = QColor("#f5f5f5")
COMMANDED = QColor("#ffb300")
PAD = QColor("#9e9e9e")
STOP = QColor("#e53935")
RIM = QColor("#5f6368")
FACE = QColor("#202124")
GROUND = QColor("#3e2f1f")


class PointingView(QWidget):
    def __init__(self, color: str = "#4fc3f7", parent: QWidget | None = None):
        super().__init__(parent)
        self.rocket = QColor(color)
        self.az: float | None = None
        self.el: float | None = None
        self.cmd: tuple[float, float] | None = None
        self.aim: tuple[float, float] | None = None
        self.pad: tuple[float, float] | None = None
        self.north = 0.0
        self.alive = False
        self.setMinimumSize(1, 100)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip(__doc__.split("\n\n", 1)[1])

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(300, 150)

    def set_state(self, s: dict[str, Any], aim: dict[str, Any] | None = None) -> None:
        self.az, self.el = s.get("az"), s.get("el")
        tgt = s.get("target")
        self.cmd = (tgt[0], tgt[1]) if tgt else None
        pad = s.get("pad")
        self.pad = (pad["az"], pad["el"]) if pad else None
        self.north = s.get("north") or 0.0
        self.alive = bool(s.get("connected")) and s.get("device_state") not in ("disabled", "unknown")
        if aim is not None:
            self.aim = (aim["az"], aim["el"])
        self.update()

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _e: Any) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        across = min(h - 4, (w - 12) / 2)  # the two dials side by side, or one above the other
        down = min(w - 4, (h - 12) / 2)
        size = max(across, down)
        r = size / 2 - 10
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, r / 7))
        f.setBold(True)
        p.setFont(f)
        if across >= down:
            gap = (w - 2 * size) / 3
            centres = (QPointF(gap + size / 2, h / 2), QPointF(2 * gap + 1.5 * size, h / 2))
        else:
            gap = (h - 2 * size) / 3
            centres = (QPointF(w / 2, gap + size / 2), QPointF(w / 2, 2 * gap + 1.5 * size))
        self._compass(p, centres[0], r)
        self._side(p, centres[1], r)
        p.end()

    @staticmethod
    def _at(c: QPointF, r: float, deg: float) -> QPointF:
        """Compass point: 0 = up (north), clockwise."""
        a = math.radians(deg)
        return QPointF(c.x() + r * math.sin(a), c.y() - r * math.cos(a))

    @staticmethod
    def _el_at(c: QPointF, r: float, deg: float) -> QPointF:
        """Side-view point: 0 = right (the way the antenna faces), 90 = up."""
        a = math.radians(deg)
        return QPointF(c.x() + r * math.cos(a), c.y() - r * math.sin(a))

    def _face(self, p: QPainter, c: QPointF, r: float) -> None:
        p.setPen(QPen(RIM, 2))
        p.setBrush(FACE)
        p.drawEllipse(c, r, r)

    def _needle(self, p: QPainter, c: QPointF, tip: QPointF, color: QColor, width: float,
                dashed: bool = False) -> None:
        pen = QPen(color, width, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(c, tip)
        if not dashed:  # arrowhead
            ang = math.atan2(tip.y() - c.y(), tip.x() - c.x())
            s = width * 3.2
            x, y = tip.x(), tip.y()
            head = QPolygonF([tip] + [QPointF(x - s * math.cos(ang + k), y - s * math.sin(ang + k))
                                      for k in (-0.45, 0.45)])
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(head)

    def _marks(self, p: QPainter, c: QPointF, r: float, at: Any,
               aim: float | None, pad: float | None) -> None:
        if pad is not None:  # pad: a small grey triangle just inside the rim, pointing out
            tip, base = at(c, r - 2, pad), at(c, r - 14, pad)
            dx, dy = (tip.y() - base.y()) * 0.45, (base.x() - tip.x()) * 0.45
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(PAD)
            p.drawPolygon(QPolygonF([tip, QPointF(base.x() + dx, base.y() + dy),
                                     QPointF(base.x() - dx, base.y() - dy)]))
        if aim is not None:  # the rocket: a hollow ring in its vehicle colour
            p.setPen(QPen(self.rocket, 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(at(c, r * 0.82, aim), r * 0.1, r * 0.1)

    def _pointers(self, p: QPainter, c: QPointF, r: float, at: Any,
                  cmd: float | None, now: float | None) -> None:
        if cmd is not None:
            self._needle(p, c, at(c, r * 0.92, cmd), COMMANDED, max(2.0, r / 30), dashed=True)
        if now is not None:
            self._needle(p, c, at(c, r * 0.8, now), NOW if self.alive else RIM, max(3.0, r / 18))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(NOW if self.alive else RIM)
        p.drawEllipse(c, r / 14 + 2, r / 14 + 2)

    def _compass(self, p: QPainter, c: QPointF, r: float) -> None:
        self._face(p, c, r)
        for d in range(0, 360, 15):
            long = d % 90 == 0
            p.setPen(QPen(RIM if d % 45 else NOW, 2 if long else 1))
            p.drawLine(self._at(c, r, d), self._at(c, r - (9 if long else 5), d))
        fm = p.fontMetrics()
        for d, label in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            q = self._at(c, r - 9 - fm.height() * 0.6, d)
            p.setPen(STOP if label == "N" else NOW)
            p.drawText(QRectF(q.x() - 20, q.y() - fm.height() / 2, 40, fm.height()),
                       Qt.AlignmentFlag.AlignCenter, label)
        stop = self.north + 180  # the pan servo's end stop, behind its zero
        p.setPen(QPen(STOP, 5))
        p.drawLine(self._at(c, r + 4, stop), self._at(c, r - 6, stop))
        p.setPen(QPen(NOW, 2))  # pan 0: a short white tick outside the rim
        p.drawLine(self._at(c, r + 1, self.north), self._at(c, r + 7, self.north))
        self._marks(p, c, r, self._at, self.aim[0] if self.aim else None,
                    self.pad[0] if self.pad else None)
        self._pointers(p, c, r, self._at, self.cmd[0] if self.cmd else None, self.az)

    def _side(self, p: QPainter, c: QPointF, r: float) -> None:
        self._face(p, c, r)
        ground = QPainterPath()
        ground.moveTo(c)
        ground.arcTo(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 180, 180)
        ground.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(GROUND)
        p.drawPath(ground)
        p.setPen(QPen(RIM, 1))
        p.drawLine(QPointF(c.x() - r, c.y()), QPointF(c.x() + r, c.y()))  # horizon
        for d in range(-180, 180, 15):
            long = d % 90 == 0
            p.setPen(QPen(NOW if d % 45 == 0 else RIM, 2 if long else 1))
            p.drawLine(self._el_at(c, r, d), self._el_at(c, r - (9 if long else 5), d))
        fm = p.fontMetrics()
        p.setPen(NOW)
        for d in (0, 90, 180):
            txt = f"{d}"
            inset = fm.height() * 0.6 if d == 90 else fm.horizontalAdvance(txt) / 2 + 3
            q = self._el_at(c, r - 9 - inset, d)
            p.drawText(QRectF(q.x() - 20, q.y() - fm.height() / 2, 40, fm.height()),
                       Qt.AlignmentFlag.AlignCenter, txt)
        p.setPen(PAD)
        p.drawText(QRectF(c.x() - r, c.y() + r * 0.35, 2 * r, fm.height()),
                   Qt.AlignmentFlag.AlignCenter, "ELEV")
        self._marks(p, c, r, self._el_at, self.aim[1] if self.aim else None,
                    self.pad[1] if self.pad else None)
        self._pointers(p, c, r, self._el_at, self.cmd[1] if self.cmd else None, self.el)


class NudgePad(QWidget):
    """Drag the dot to offset a tracker from the rocket: right = more azimuth, up = more
    elevation. It stays where you leave it; double-click (or Home) centres it, arrow keys
    move it 0.5° (Shift: 2°). ``changed(daz, del)`` is called as it moves."""

    def __init__(self, limit: float = 20.0, color: str = "#4fc3f7", parent: QWidget | None = None):
        super().__init__(parent)
        self.limit = limit
        self.dot = QColor(color)
        self.daz = self.del_ = 0.0
        self.changed: Any = None
        self.setMinimumSize(96, 96)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip("Offset from the rocket (auto-aim): drag the dot. Right = more azimuth,\n"
                        "up = more elevation. Stays where you leave it.\n"
                        "Double-click or Home: back to centre. Arrow keys: 0.5° (Shift: 2°).")

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(120, 120)

    def heightForWidth(self, w: int) -> int:  # noqa: N802 - Qt API
        return w

    def _box(self) -> QRectF:
        side = min(self.width(), self.height()) - 4
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def set_offset(self, daz: float, del_: float, notify: bool = True) -> None:
        lim = self.limit
        daz, del_ = max(-lim, min(lim, daz)), max(-lim, min(lim, del_))
        if (daz, del_) == (self.daz, self.del_):
            return
        self.daz, self.del_ = daz, del_
        self.update()
        if notify and self.changed:
            self.changed(daz, del_)

    def _from_pos(self, pos: QPointF) -> None:
        b = self._box()
        fx = (pos.x() - b.center().x()) / (b.width() / 2)
        fy = (b.center().y() - pos.y()) / (b.height() / 2)
        self.set_offset(round(fx * self.limit * 2) / 2, round(fy * self.limit * 2) / 2)  # 0.5° steps

    def mousePressEvent(self, e: Any) -> None:  # noqa: N802 - Qt API
        self._from_pos(e.position())

    def mouseMoveEvent(self, e: Any) -> None:  # noqa: N802 - Qt API
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._from_pos(e.position())

    def mouseDoubleClickEvent(self, _e: Any) -> None:  # noqa: N802 - Qt API
        self.set_offset(0.0, 0.0)

    def keyPressEvent(self, e: Any) -> None:  # noqa: N802 - Qt API
        step = 2.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 0.5
        k = e.key()
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0),
                 Qt.Key.Key_Up: (0, step), Qt.Key.Key_Down: (0, -step)}
        if k in moves:
            dx, dy = moves[k]
            self.set_offset(self.daz + dx, self.del_ + dy)
        elif k == Qt.Key.Key_Home:
            self.set_offset(0.0, 0.0)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e: Any) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        b = self._box()
        c = b.center()
        p.setPen(QPen(COMMANDED if self.hasFocus() else RIM, 2))
        p.setBrush(FACE)
        p.drawRoundedRect(b, 6, 6)
        p.setPen(QPen(RIM, 1, Qt.PenStyle.DotLine))
        for f in (0.25, 0.5, 0.75):  # quarter-range rings
            p.drawEllipse(c, b.width() / 2 * f, b.height() / 2 * f)
        p.setPen(QPen(RIM, 1))
        p.drawLine(QPointF(b.left(), c.y()), QPointF(b.right(), c.y()))
        p.drawLine(QPointF(c.x(), b.top()), QPointF(c.x(), b.bottom()))
        f = QFont(self.font())
        f.setPixelSize(max(9, int(b.width() / 11)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(PAD)
        fm = p.fontMetrics()
        p.drawText(QRectF(b.left() + 4, b.top() + 2, b.width() - 8, fm.height()),
                   Qt.AlignmentFlag.AlignLeft, f"±{self.limit:g}°")
        p.drawText(QRectF(b.left(), b.top() + 2, b.width() - 4, fm.height()),
                   Qt.AlignmentFlag.AlignRight, "+el")
        p.drawText(QRectF(b.left(), c.y() - fm.height(), b.width() - 4, fm.height()),
                   Qt.AlignmentFlag.AlignRight, "+az")
        x = c.x() + self.daz / self.limit * b.width() / 2
        y = c.y() - self.del_ / self.limit * b.height() / 2
        off = bool(self.daz or self.del_)
        if off:
            p.setPen(QPen(self.dot, 2))
            p.drawLine(c, QPointF(x, y))
        p.setPen(QPen(NOW, 2))
        p.setBrush(self.dot if off else RIM)
        rad = max(6.0, b.width() / 14)
        p.drawEllipse(QPointF(x, y), rad, rad)
        p.setPen(NOW if off else PAD)
        txt = f"{self.daz:+.1f}°  {self.del_:+.1f}°" if off else "on the rocket"
        p.drawText(QRectF(b.left(), b.bottom() - fm.height() - 2, b.width(), fm.height()),
                   Qt.AlignmentFlag.AlignCenter, txt)
        p.end()
