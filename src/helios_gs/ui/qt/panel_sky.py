"""Sky View: the sky dome from the ground station, with everything in it.

A polar plot: the centre is straight up, the rim is the horizon, north is up.
It shows each stage (and the path it traced across the sky), where every
tracker is pointing and where auto-aim wants it, and the sun with a keep-out
ring. At a glance you see whether a tracker has lost its rocket, which way
to look, and when a stage is about to vanish into the sun's glare (for the
visual spotters, and so the tracking camera is not pointed at the sun).
"""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ...core.sun import angle_between, sun_az_el
from . import theme
from .options import Opt
from .panels import Panel
from .panels_flight import STAGES, vcolor

TRACKER_COLORS = ("#e0e0e0", "#b39ddb", "#80cbc4", "#f48fb1")


def look_angles(target: dict[str, float], site: dict[str, float]) -> tuple[float, float, float] | None:
    """(az deg, el deg, slant range m) from ``site`` to ``target`` (lat/lon/alt_m), or None."""
    try:
        import pymap3d

        az, el, rng = pymap3d.geodetic2aer(target["lat"], target["lon"], target["alt_m"],
                                           site["lat"], site["lon"], site.get("alt_m") or 0.0)
    except (KeyError, TypeError, ValueError, ImportError):
        return None
    return float(az), float(el), float(rng)


class SkyWidget(QWidget):
    """Polar sky plot. Feed it :attr:`stages`, :attr:`trackers` and :attr:`sun`, then ``update()``."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(160, 160)
        #: stage -> {"az", "el", "range", "trail": deque[(az, el)]}
        self.stages: dict[str, dict[str, Any]] = {}
        #: tracker name -> {"az", "el", "target": (az, el) | None, "label", "color"}
        self.trackers: dict[str, dict[str, Any]] = {}
        self.sun: tuple[float, float] | None = None
        self.keepout_deg = 15.0
        self.east_left = False  # star-chart orientation (looking up) instead of map-style
        self.show_trails = True
        self.label_pt = 10
        self.warnings: list[str] = []

    # geometry
    def _frame(self) -> tuple[QPointF, float]:
        m = 26.0
        r = max(10.0, min(self.width(), self.height()) / 2 - m)
        return QPointF(self.width() / 2, self.height() / 2), r

    def to_xy(self, az: float, el: float) -> QPointF:
        c, r = self._frame()
        rr = r * (90.0 - max(-5.0, min(90.0, el))) / 90.0
        a = math.radians(az)
        sx = -math.sin(a) if self.east_left else math.sin(a)
        return QPointF(c.x() + rr * sx, c.y() - rr * math.cos(a))

    def paintEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, r = self._frame()
        # dome
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(theme.color("plot_bg")))
        p.drawEllipse(c, r, r)
        faint = QColor(t.faint)
        muted = QColor(t.muted)
        p.setBrush(Qt.BrushStyle.NoBrush)
        f = QFont()
        f.setPointSize(max(7, self.label_pt - 1))
        p.setFont(f)
        for el in (0, 30, 60):
            rr = r * (90 - el) / 90
            p.setPen(QPen(muted if el == 0 else faint, 1.5 if el == 0 else 1))
            p.drawEllipse(c, rr, rr)
            if el:
                p.setPen(muted)
                p.drawText(QPointF(c.x() + 3, c.y() - rr - 2), f"{el}°")
        for az in range(0, 360, 30):
            p.setPen(QPen(faint, 1, Qt.PenStyle.DotLine))
            p.drawLine(c, self.to_xy(az, 0))
        fb = QFont(f)
        fb.setBold(True)
        fb.setPointSize(self.label_pt + 1)
        p.setFont(fb)
        for az, name in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            q = self.to_xy(az, -9)
            p.setPen(QColor(t.text) if name == "N" else muted)
            p.drawText(QRectF(q.x() - 12, q.y() - 10, 24, 20), Qt.AlignmentFlag.AlignCenter, name)
        # sun + keep-out ring
        if self.sun and self.sun[1] > -5:
            s = self.to_xy(*self.sun)
            ring = r * self.keepout_deg / 90
            p.setPen(QPen(QColor(255, 193, 7, 160), 1.2, Qt.PenStyle.DashLine))
            p.setBrush(QColor(255, 193, 7, 28))
            p.drawEllipse(s, ring, ring)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#ffca28"))
            p.drawEllipse(s, 7, 7)
            p.setPen(QPen(QColor("#ffca28"), 1.5))
            for k in range(8):
                a = k * math.pi / 4
                p.drawLine(QPointF(s.x() + 10 * math.cos(a), s.y() + 10 * math.sin(a)),
                           QPointF(s.x() + 14 * math.cos(a), s.y() + 14 * math.sin(a)))
        # stages: trail + dot + label
        f.setPointSize(self.label_pt)
        f.setBold(True)
        for v, st in self.stages.items():
            col = vcolor(v)
            if self.show_trails and len(st["trail"]) > 1:
                path = QPainterPath()
                for i, (az, el) in enumerate(st["trail"]):
                    q = self.to_xy(az, el)
                    path.moveTo(q) if i == 0 else path.lineTo(q)
                tc = QColor(col)
                tc.setAlpha(150)
                p.setPen(QPen(tc, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
            if st.get("az") is None:
                continue
            q = self.to_xy(st["az"], st["el"])
            below = st["el"] < 0
            p.setPen(QPen(QColor(t.text), 2))
            p.setBrush(Qt.BrushStyle.NoBrush if below else col)
            if below:
                p.setPen(QPen(col, 2, Qt.PenStyle.DashLine))
            p.drawEllipse(q, 7, 7)
            p.setFont(f)
            p.setPen(col)
            txt = f"{v.upper()}  {st['el']:.0f}°"
            p.drawText(QPointF(q.x() + 11, q.y() - 8), txt)
        # trackers: crosshair where it points, ring where it should, line between
        for i, (_name, tr) in enumerate(sorted(self.trackers.items())):
            if tr.get("az") is None or tr.get("el") is None:
                continue
            col = QColor(tr.get("color") or TRACKER_COLORS[i % len(TRACKER_COLORS)])
            q = self.to_xy(tr["az"], tr["el"])
            tgt = tr.get("target")
            if tgt:
                g = self.to_xy(*tgt)
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(q, g)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(col, 1.5))
                p.drawEllipse(g, 5, 5)
            p.setPen(QPen(col, 2))
            p.drawLine(QPointF(q.x() - 9, q.y()), QPointF(q.x() + 9, q.y()))
            p.drawLine(QPointF(q.x(), q.y() - 9), QPointF(q.x(), q.y() + 9))
            p.setFont(f)
            p.drawText(QPointF(q.x() + 10, q.y() + 16), tr.get("label", _name))
        # warnings along the bottom
        if self.warnings:  # top-left, on a backing so rings and labels don't show through
            p.setFont(fb)
            fm = p.fontMetrics()
            y = 6
            for w in self.warnings:
                box = fm.boundingRect(w).adjusted(-6, -3, 6, 3)
                box.moveTopLeft(QPointF(4, y).toPoint())
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 170))
                p.drawRoundedRect(box, 4, 4)
                p.setPen(QColor(t.bad))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, w)
                y += box.height() + 4
        p.end()


class SkyPanel(Panel):
    """Sky View: stages, trackers and the sun on a polar az/el plot from the station."""

    title = "Sky"

    def __init__(self, api: Any):
        super().__init__(api)
        self.sub = api.subscribe("vehicle.*", "tracker.*")
        self.sky = SkyWidget()
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: gray")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.sky, 1)
        lay.addWidget(self.info)
        self.site = api.station_location
        self._sun_at = 0.0
        self.trails: dict[str, deque[tuple[float, float]]] = {v: deque(maxlen=2000) for v in STAGES}
        if not self.site:
            self.info.setText("Set station.location in the config to place things in the sky.")
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("east_left", "Star-chart orientation (east on the left)", False,
                tip="Off: like a map (east right). On: as if lying down looking up."),
            Opt("trails", "Show sky tracks", True),
            Opt("sun", "Show the sun", True),
            Opt("keepout", "Sun keep-out radius (deg)", 15, minimum=0, maximum=60,
                tip="Warn when a tracker or a stage comes this close to the sun"),
            Opt("label_pt", "Label size (pt)", 10, minimum=6, maximum=48),
        ]

    def apply_options(self) -> None:
        o = self.opts
        self.sky.east_left = bool(o["east_left"])
        self.sky.show_trails = bool(o["trails"])
        self.sky.keepout_deg = float(o["keepout"])
        self.sky.label_pt = int(o["label_pt"])
        if not o["sun"]:
            self.sky.sun = None
        self.sky.update()

    def update_sun(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self.site and self.opts["sun"]:
            self.sky.sun = sun_az_el(self.site["lat"], self.site["lon"], now)
        self._sun_at = now

    def ingest(self, topic: str, d: Any) -> None:
        cat, _, name = topic.partition(".")
        if not isinstance(d, dict):
            return
        if cat == "vehicle" and self.site:
            if d.get("phase") == "pad" or d.get("lat") is None:
                if d.get("phase") == "pad":
                    self.trails.get(name, deque()).clear()
                return
            alt = d.get("alt_msl")
            if alt is None:
                alt = (d.get("alt_agl") or 0.0) + (self.site.get("alt_m") or 0.0)
            la = look_angles({"lat": d["lat"], "lon": d["lon"], "alt_m": alt}, self.site)
            if la is None:
                return
            az, el, rng = la
            tr = self.trails.setdefault(name, deque(maxlen=2000))
            if rng < 150:  # right over the station: no meaningful direction yet
                return
            if not tr or abs(tr[-1][0] - az) + abs(tr[-1][1] - el) > 0.25:
                tr.append((az, el))
            self.sky.stages[name] = {"az": az, "el": el, "range": rng, "trail": tr}
        elif cat == "tracker":
            tgt = d.get("target")
            self.sky.trackers[name] = {
                "az": d.get("az"), "el": d.get("el"), "label": self.api.label(name),
                "target": tuple(tgt) if isinstance(tgt, (list, tuple)) and len(tgt) == 2
                and None not in tgt else None}

    def check(self) -> list[str]:
        """Sun keep-out warnings, also shown in the panel."""
        out = []
        sun = self.sky.sun
        if sun and sun[1] > -1 and self.opts["keepout"] > 0:
            ko = float(self.opts["keepout"])
            for _n, tr in sorted(self.sky.trackers.items()):
                if tr.get("az") is not None and tr.get("el") is not None:
                    a = angle_between(tr["az"], tr["el"], *sun)
                    if a < ko:
                        out.append(f"☀ {tr['label']} pointing {a:.0f}° from the sun")
            for v, st in self.sky.stages.items():
                if st.get("az") is not None and st["el"] > 0:
                    a = angle_between(st["az"], st["el"], *sun)
                    if a < ko:
                        out.append(f"☀ {v.upper()} {a:.0f}° from the sun: spotters may lose it")
        self.sky.warnings = out
        return out

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        for m in msgs:
            self.ingest(m.topic, m.data)
        if time.time() - self._sun_at > 10:
            self.update_sun()
        if not visible:
            return
        self.check()
        bits = []
        for v, st in sorted(self.sky.stages.items()):
            km = st["range"] / 1000
            rng = f"{km:.1f} km" if self.api.ui_settings.units == "metric" else f"{km / 1.609344:.1f} mi"
            bits.append(f"{v.upper()} az {st['az']:.0f}° el {st['el']:.0f}° · {rng}")
        if self.sky.sun:
            bits.append(f"sun az {self.sky.sun[0]:.0f}° el {self.sky.sun[1]:.0f}°")
        if self.site:
            self.info.setText("\n".join(bits))
        self.sky.update()
