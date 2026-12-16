"""Mission header strip: branding, mission clock, per-stage chips, GO/NO-GO, recording, clocks.

One custom-painted widget (a single paint per update, no child widgets), so it
stays cheap at any tick rate. Clicking the clock, a stage chip or the GO pill
calls the matching ``on_click`` handler (the window uses these to bring the
Timeline, Attitude/Map or Health panel to the front).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .. import units as U
from . import theme
from .panels import VEHICLE_COLORS
from .panels_flight import fmt_clock

STAGES = ("sustainer", "booster")

MODE_COLORS = {"flight": "ok", "countdown": "warn", "hold": "bad", "idle": "muted"}
PHASE_TEXT = {"pad": "PAD", "boost": "BOOST", "coast": "COAST", "drogue": "DROGUE", "main": "MAIN",
              "landed": "LANDED", "burnout": "COAST", "apogee": "APOGEE"}


class HeaderBar(QWidget):
    HEIGHT = 58

    def __init__(self, api: Any, parent: QWidget | None = None):
        super().__init__(parent)
        self.api = api
        self.setFixedHeight(self.HEIGHT)
        self.setMouseTracking(True)
        self.sub = api.subscribe("vehicle.*", "mission.*", maxsize=2000)
        self.mission: dict[str, Any] = {}
        self.vehicles: dict[str, dict[str, Any]] = {}
        self.go: bool | None = None
        self.go_detail = ""
        self.on_click: dict[str, Callable[[], None]] = {}
        self._hits: list[tuple[QRectF, str]] = []
        self._logo: QPixmap | None = None
        path = api.logo_path
        if path:
            pm = QPixmap(path)
            if not pm.isNull():
                self._logo = pm.scaledToHeight(40, Qt.TransformationMode.SmoothTransformation)
        self.show_seconds_utc = True
        self._last_paint = 0.0

    # ------------------------------------------------------------------ data
    def tick(self, go: bool | None, detail: str = "") -> None:
        for m in self.sub.drain():
            cat, _, name = m.topic.partition(".")
            if cat == "vehicle":
                self.vehicles[name] = m.data
            else:
                self.mission = m.data
        self.go, self.go_detail = go, detail
        now = time.monotonic()
        if now - self._last_paint >= 0.1:  # 10 Hz is plenty for a clock
            self._last_paint = now
            self.update()

    def t_plus(self) -> float | None:
        m = self.mission
        if m.get("t0") is not None and m.get("mode") in ("flight", "countdown"):
            return time.time() - m["t0"]
        return m.get("t_plus")

    # --------------------------------------------------------------- drawing
    @staticmethod
    def _font(pt: float, bold: bool = False, mono: bool = False, spacing: float = 0) -> QFont:
        f = QFont("Menlo, Consolas, DejaVu Sans Mono, monospace") if mono else QFont()
        f.setPointSizeF(pt)
        f.setBold(bold)
        if spacing:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
        return f

    def _pill(self, p: QPainter, x: float, cy: float, text: str, fg: QColor, filled: bool,
              pt: float = 8.5) -> QRectF:
        f = self._font(pt, True, spacing=1.2)
        fm = QFontMetricsF(f)
        r = QRectF(x, cy - fm.height() / 2 - 3, fm.horizontalAdvance(text) + 16, fm.height() + 6)
        path = QPainterPath()
        path.addRoundedRect(r, r.height() / 2, r.height() / 2)
        if filled:
            p.fillPath(path, fg)
            p.setPen(QColor("#ffffff") if fg.lightness() < 170 else QColor("#000000"))
        else:
            bg = QColor(fg)
            bg.setAlpha(40)
            p.fillPath(path, bg)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(fg, 1))
            p.drawPath(path)
            p.setPen(fg)
        p.setFont(f)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        return r

    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(t.bg))
        p.setPen(QPen(QColor(t.border), 1))
        p.drawLine(QPointF(0, h - 0.5), QPointF(w, h - 0.5))
        self._hits = []
        x = 12.0
        cy = h / 2

        # Branding: logo (or a mark) + mission name over station name.
        if self._logo is not None:
            p.drawPixmap(QPointF(x, cy - self._logo.height() / 2), self._logo)
            x += self._logo.width() + 10
        else:
            self._mark(p, QPointF(x + 18, cy), 17, theme.color("accent"))
            x += 46
        name = (self.api.mission_name or "").upper()
        p.setFont(self._font(14, True, spacing=3))
        p.setPen(theme.color("text"))
        fm = QFontMetricsF(p.font())
        p.drawText(QPointF(x, cy - 2), name)
        name_w = fm.horizontalAdvance(name)
        p.setFont(self._font(8.5))
        p.setPen(theme.color("muted"))
        station = self.api.station_name
        p.drawText(QPointF(x, cy + 15), station)
        x += max(name_w, QFontMetricsF(p.font()).horizontalAdvance(station)) + 26

        # Mission clock.
        mode = self.mission.get("mode", "idle")
        col = theme.color(MODE_COLORS.get(mode, "muted"))
        clock = fmt_clock(self.t_plus()) if self.mission else "T  --:--:--"
        f = self._font(21, True, mono=True)
        p.setFont(f)
        p.setPen(col)
        cw = QFontMetricsF(f).horizontalAdvance("T+ 00:00:00")
        p.drawText(QRectF(x, 4, cw, h - 22),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, clock)
        label = {"idle": "NO T-0", "hold": "HOLD", "countdown": "COUNTDOWN", "flight": "FLIGHT"}.get(
            mode, mode.upper())
        if mode == "hold" and self.mission.get("hold_left_s") is not None:
            label = f"HOLD · T−{self.mission['hold_left_s']:.0f}s"
        p.setFont(self._font(7.5, True, spacing=2))
        p.drawText(QPointF(x + 2, h - 8), label)
        self._hits.append((QRectF(x, 0, cw, h), "clock"))
        x += cw + 24

        # Right side first (fixed), so the chips get whatever is left.
        right = w - 12.0
        p.setFont(self._font(10.5, True, mono=True))
        fmc = QFontMetricsF(p.font())
        utc = time.strftime("%H:%M:%SZ", time.gmtime())
        local = time.strftime("%H:%M:%S")
        tw = max(fmc.horizontalAdvance(utc), fmc.horizontalAdvance(local + " L"))
        p.setPen(theme.color("text"))
        p.drawText(QRectF(right - tw, cy - 19, tw, 18), Qt.AlignmentFlag.AlignRight, utc)
        p.setPen(theme.color("muted"))
        p.drawText(QRectF(right - tw, cy + 1, tw, 18), Qt.AlignmentFlag.AlignRight, local + " L")
        right -= tw + 18

        up = self.api.uptime_s
        if up is not None:
            rec = f"REC {int(up // 3600):d}:{int(up % 3600 // 60):02d}:{int(up % 60):02d}"
            f = self._font(9, True, spacing=1)
            rw = QFontMetricsF(f).horizontalAdvance(rec)
            p.setFont(f)
            blink = int(time.time() * 2) % 2 == 0
            dot = theme.color("bad")
            if not blink:
                dot.setAlpha(90)
            p.setBrush(dot)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(right - rw - 10, cy), 5, 5)
            p.setPen(theme.color("muted"))
            p.drawText(QRectF(right - rw, cy - 9, rw, 18), Qt.AlignmentFlag.AlignVCenter, rec)
            self._hits.append((QRectF(right - rw - 16, 0, rw + 16, h), "rec"))
            right -= rw + 32

        go_text = "GO" if self.go else ("NO-GO" if self.go is False else "—")
        go_col = theme.color("ok" if self.go else "bad" if self.go is False else "muted")
        f = self._font(12, True, spacing=2)
        gw = QFontMetricsF(f).horizontalAdvance(go_text) + 26
        r = self._pill(p, right - gw, cy, go_text, go_col, filled=bool(self.go is not None), pt=12)
        self._hits.append((r, "go"))
        right = r.left() - 20

        # Stage chips in the remaining space.
        chips = list(STAGES)
        avail = right - x
        if avail > 160:
            cw = min(330.0, (avail - 10 * (len(chips) - 1)) / len(chips))
            for v in chips:
                self._chip(p, QRectF(x, 7, cw, h - 14), v)
                self._hits.append((QRectF(x, 0, cw, h), f"stage:{v}"))
                x += cw + 10
        p.end()

    def _mark(self, p: QPainter, c: QPointF, r: float, col: QColor) -> None:
        """Placeholder brand mark: a sun-like ring with a rocket chevron (replace via ``station.logo``)."""
        p.setPen(QPen(col, 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r, r)
        path = QPainterPath()
        path.moveTo(c + QPointF(0, -r * 0.62))
        path.lineTo(c + QPointF(r * 0.38, r * 0.45))
        path.lineTo(c + QPointF(0, r * 0.22))
        path.lineTo(c + QPointF(-r * 0.38, r * 0.45))
        path.closeSubpath()
        p.fillPath(path, col)

    def _chip(self, p: QPainter, r: QRectF, v: str) -> None:
        t = theme.current()
        st = self.vehicles.get(v)
        vc = QColor(VEHICLE_COLORS.get(v, t.accent))
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.fillPath(path, QColor(t.raised))
        p.setBrush(Qt.BrushStyle.NoBrush)  # drawPath fills with the current brush
        p.setPen(QPen(QColor(t.border), 1))
        p.drawPath(path)
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(r.left(), r.top(), 5, r.height()), 2.5, 2.5)
        p.fillPath(bar, vc)
        x = r.left() + 14
        p.setFont(self._font(7.5, True, spacing=2))
        p.setPen(vc)
        p.drawText(QPointF(x, r.top() + 14), v.upper())
        units = self.api.ui_settings.units
        stale = not st or (st.get("alt_agl") is None and st.get("lat") is None)
        if stale:
            p.setFont(self._font(10, True))
            p.setPen(theme.color("faint"))
            p.drawText(QPointF(x, r.bottom() - 8), "NO DATA")
            return
        phase = str(st.get("phase") or "").lower()
        ptxt = PHASE_TEXT.get(phase, phase.upper() or "—")
        fm = QFontMetricsF(self._font(7.5, True, spacing=2))
        self._pill(p, x + fm.horizontalAdvance(v.upper()) + 10, r.top() + 10, ptxt, vc, False, pt=6.5)
        alt = U.alt(st.get("alt_agl"), units)
        spd = U.speed(st.get("speed"), units)
        p.setFont(self._font(13, True, mono=True))
        p.setPen(theme.color("text"))
        p.drawText(QPointF(x, r.bottom() - 7), alt)
        aw = QFontMetricsF(p.font()).horizontalAdvance(alt)
        p.setFont(self._font(10, False, mono=True))
        p.setPen(theme.color("muted"))
        if x + aw + 14 + QFontMetricsF(p.font()).horizontalAdvance(spd) < r.right() - 6:
            p.drawText(QPointF(x + aw + 14, r.bottom() - 7), spd)
        if "alt_agl" in (st.get("stale") or ()):
            p.setFont(self._font(6.5, True, spacing=1))
            p.setPen(theme.color("warn"))
            p.drawText(QRectF(r.right() - 60, r.top() + 4, 54, 12), Qt.AlignmentFlag.AlignRight, "STALE")

    # ---------------------------------------------------------------- input
    def hit(self, pos: QPointF) -> str | None:
        for r, key in self._hits:
            if r.contains(pos):
                return key
        return None

    def mousePressEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        key = self.hit(ev.position())
        if key:
            fn = self.on_click.get(key) or self.on_click.get(key.split(":")[0])
            if fn:
                fn()

    def mouseMoveEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        key = self.hit(ev.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if key and (
            key in self.on_click or key.split(":")[0] in self.on_click) else Qt.CursorShape.ArrowCursor)
        tips = {"go": self.go_detail or "Preflight status (click for Health)",
                "clock": "Mission clock (click for Timeline)", "rec": f"Recording to {self.api.session_dir}"}
        self.setToolTip(tips.get(key or "", "Click for Attitude" if key and key.startswith("stage") else ""))
