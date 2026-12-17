"""Recovery: where each stage is, which way to walk, and files for phones.

One card per stage with a compass arrow, distance and bearing from you (the
ground station's own GPS if a radio reports one, else ``station.location``),
the last GPS fix and how old it is, and the predicted landing spot while it
descends (often the best guess when the link drops before touchdown).

Coordinates show in the format the team's devices want (decimal, degrees +
decimal minutes, or DMS); *Copy* puts them on the clipboard for a chat or
text message. *Save GPX/KML* writes ``recovery.gpx`` and ``recovery.kml`` to
the session folder (open in Google Earth, Gaia, OnX, a handheld GPS); with
*auto-save* they are rewritten whenever a stage lands or loses signal.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...recovery import Waypoint, compass, distance_bearing, fmt_coord, fmt_distance, gpx, kml
from . import theme
from .options import Opt
from .panels import MONO, Panel
from .panels_flight import STAGES, vcolor

#: A fix older than this counts as "signal lost".
LOST_S = 10.0


def fmt_age(s: float) -> str:
    if s < 2:
        return "live"
    if s < 90:
        return f"{s:.0f} s ago"
    if s < 3600:
        return f"{s // 60:.0f} min {s % 60:02.0f} s ago"
    return f"{s / 3600:.1f} h ago"


class Arrow(QWidget):
    """A compass rose with an arrow at :attr:`bearing` (None: no direction)."""

    def __init__(self, color: QColor):
        super().__init__()
        self.color = color
        self.bearing: float | None = None
        self.setMinimumSize(70, 70)

    def paintEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = min(self.width(), self.height())
        c = QPointF(self.width() / 2, self.height() / 2)
        r = s / 2 - 4
        p.setPen(QPen(QColor(t.faint), 1.5))
        p.drawEllipse(c, r, r)
        f = QFont()
        f.setPointSize(max(7, int(s / 11)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(t.muted))
        p.drawText(QPointF(c.x() - f.pointSize() * 0.4, c.y() - r + f.pointSize() + 3), "N")
        if self.bearing is None:
            p.drawText(QPointF(c.x() - 4, c.y() + 5), "?")
            p.end()
            return
        a = math.radians(self.bearing)
        dx, dy = math.sin(a), -math.cos(a)
        tip = QPointF(c.x() + dx * r * 0.85, c.y() + dy * r * 0.85)
        tail = QPointF(c.x() - dx * r * 0.55, c.y() - dy * r * 0.55)
        nx, ny = -dy, dx
        w = r * 0.28
        head = QPolygonF([tip, QPointF(c.x() + nx * w, c.y() + ny * w),
                          QPointF(c.x() - nx * w, c.y() - ny * w)])
        pen = QPen(self.color, max(3.0, r * 0.12))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(tail, c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.color)
        p.drawPolygon(head)
        p.end()


class StageCard(QFrame):
    def __init__(self, stage: str, on_copy: Any):
        super().__init__()
        self.stage = stage
        self.setFrameShape(QFrame.Shape.StyledPanel)
        col = vcolor(stage)
        self.arrow = Arrow(col)
        self.title = QLabel(stage.upper())
        self.title.setStyleSheet(f"font-weight:800;letter-spacing:3px;color:{col.name()}")
        self.status = QLabel("NO FIX YET")
        self.status.setStyleSheet("font-weight:700;letter-spacing:1px")
        self.where = QLabel("—")  # "1.42 mi  ·  047° NE"
        self.coords = QLabel("")
        self.coords.setFont(MONO)
        self.coords.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail = QLabel("")
        self.detail.setStyleSheet("color: gray")
        self.detail.setWordWrap(True)
        self.copy = QPushButton("Copy")
        self.copy.setToolTip("Copy these coordinates")
        self.copy.clicked.connect(lambda: on_copy(self.stage))
        self.copy.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(self.title)
        top.addStretch()
        top.addWidget(self.status)
        grid = QGridLayout(self)
        grid.addWidget(self.arrow, 0, 0, 4, 1)
        grid.addLayout(top, 0, 1, 1, 2)
        grid.addWidget(self.where, 1, 1, 1, 2)
        grid.addWidget(self.coords, 2, 1)
        grid.addWidget(self.copy, 2, 2)
        grid.addWidget(self.detail, 3, 1, 1, 2)
        grid.setColumnStretch(1, 1)

    def set_sizes(self, pt: int) -> None:
        for lab, k in ((self.where, 1.6), (self.coords, 1.1), (self.title, 1.0), (self.status, 0.9)):
            f = lab.font()
            f.setPointSize(max(7, int(pt * k)))
            lab.setFont(f)
        self.arrow.setMinimumSize(int(pt * 6), int(pt * 6))


class RecoveryPanel(Panel):
    """Bearing, distance and coordinates to each stage, plus GPX/KML for phones."""

    title = "Recovery"

    def __init__(self, api: Any):
        super().__init__(api)
        self.sub = api.subscribe("vehicle.*", "position.*", "event.flight")
        #: stage -> last good fix {"lat", "lon", "alt_msl", "alt_agl", "t", "phase"}
        self.fixes: dict[str, dict[str, Any]] = {}
        #: stage -> last landing estimate {"lat", "lon", "radius_m", "t"}
        self.predicted: dict[str, dict[str, Any]] = {}
        self.landed: set[str] = set()
        self.me: dict[str, Any] | None = None  # freshest ground-station GPS fix
        self._lost: set[str] = set()
        self.cards = {v: StageCard(v, self.copy_coords) for v in STAGES}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        for c in self.cards.values():
            lay.addWidget(c)
        self.origin_lbl = QLabel("")
        self.origin_lbl.setStyleSheet("color: gray")
        save = QPushButton("Save GPX + KML")
        save.setToolTip("Write recovery.gpx and recovery.kml to the session folder")
        save.clicked.connect(self.save_files)
        self.saved = QLabel("")
        self.saved.setStyleSheet("color: gray")
        self.saved.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row = QHBoxLayout()
        row.addWidget(self.origin_lbl, 1)
        row.addWidget(save)
        lay.addLayout(row)
        lay.addWidget(self.saved)
        lay.addStretch()
        self.apply_options()

    def options(self) -> list[Opt]:
        return [
            Opt("coords", "Coordinate format", "dd", "choice", ["dd", "ddm", "dms"],
                tip="dd: 35.34712, -117.80921 · ddm: N35° 20.827' (most GPS units) · dms: N35° 20' 49.6\""),
            Opt("autosave", "Auto-save GPX/KML on landing or signal loss", True),
            Opt("use_gs_gps", "Measure from the ground station's GPS (if reported)", True),
            Opt("text_pt", "Text size (pt)", 12, minimum=7, maximum=60),
        ]

    def apply_options(self) -> None:
        for c in self.cards.values():
            c.set_sizes(int(self.opts["text_pt"]))
        self.refresh()

    # --------------------------------------------------------------- inputs
    def ingest(self, topic: str, d: Any, now: float | None = None) -> None:
        now = time.time() if now is None else now
        cat, _, name = topic.partition(".")
        if not isinstance(d, dict):
            return
        if cat == "position" and name.endswith(".gs") and d.get("lat") is not None:
            self.me = {"lat": d["lat"], "lon": d["lon"], "t": now}
        elif cat == "vehicle" and name in self.cards:
            stale = set(d.get("stale") or ())
            if d.get("phase") == "pad" and not d.get("events"):
                self.landed.discard(name)
                self.predicted.pop(name, None)
            if d.get("lat") is not None and d.get("lon") is not None and not {"lat", "lon"} & stale:
                self.fixes[name] = {"lat": d["lat"], "lon": d["lon"], "alt_msl": d.get("alt_msl"),
                                    "alt_agl": d.get("alt_agl"), "t": now, "phase": d.get("phase")}
                self._lost.discard(name)
            le = d.get("landing_est")
            if isinstance(le, dict) and le.get("lat") is not None:
                self.predicted[name] = {**le, "t": now}
            if d.get("phase") == "landed":
                self._mark_landed(name)
        elif cat == "event" and d.get("event") == "landing" and d.get("vehicle") in self.cards:
            self._mark_landed(d["vehicle"])

    def _mark_landed(self, v: str) -> None:
        if v not in self.landed:
            self.landed.add(v)
            if self.opts["autosave"]:
                self.save_files()

    def origin(self, now: float | None = None) -> tuple[dict[str, float] | None, str]:
        now = time.time() if now is None else now
        if self.opts["use_gs_gps"] and self.me and now - self.me["t"] < 30:
            return self.me, "your GPS"
        loc = self.api.station_location
        return (loc, "the station") if loc else (None, "")

    def target(self, v: str, now: float | None = None) -> tuple[dict[str, Any] | None, str]:
        """The best place to look for stage ``v``, and what it is."""
        now = time.time() if now is None else now
        fix, pred = self.fixes.get(v), self.predicted.get(v)
        if v in self.landed and fix:
            return fix, "landed"
        if fix and now - fix["t"] < LOST_S:
            return fix, "live"
        if pred and (not fix or pred["t"] >= fix["t"] - 1):
            return pred, "predicted"
        return (fix, "last fix") if fix else (None, "")

    # -------------------------------------------------------------- outputs
    def waypoints(self) -> list[Waypoint]:
        out = []
        for v in STAGES:
            fix, pred = self.fixes.get(v), self.predicted.get(v)
            if fix:
                what = "landed" if v in self.landed else "last fix"
                out.append(Waypoint(f"{v.upper()} {what}", fix["lat"], fix["lon"], fix.get("alt_msl"),
                                    fix["t"], f"alt {fix.get('alt_agl') or 0:.0f} m AGL at last fix"))
            if pred and v not in self.landed:
                out.append(Waypoint(f"{v.upper()} predicted landing", pred["lat"], pred["lon"], None,
                                    pred["t"], f"± {pred.get('radius_m') or 0:.0f} m"))
        return out

    def save_files(self) -> list[Path]:
        wps = self.waypoints()
        if not wps:
            self.saved.setText("Nothing to save yet.")
            return []
        d = Path(self.api.session_dir)
        d.mkdir(parents=True, exist_ok=True)
        paths = [d / "recovery.gpx", d / "recovery.kml"]
        paths[0].write_text(gpx(wps))
        paths[1].write_text(kml(wps, name=f"{self.api.mission_name} recovery"))
        self.saved.setText(f"Saved {len(wps)} waypoints: {paths[0]}  (+ .kml)  "
                           f"at {time.strftime('%H:%M:%S')}")
        return paths

    def copy_coords(self, v: str) -> str:
        tgt, what = self.target(v)
        if not tgt:
            return ""
        text = f"{v.upper()} ({what}): {fmt_coord(tgt['lat'], tgt['lon'], self.opts['coords'])}"
        if self.opts["coords"] != "dd":
            text += f"  [{fmt_coord(tgt['lat'], tgt['lon'], 'dd')}]"
        QGuiApplication.clipboard().setText(text)
        return text

    def refresh(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        units = getattr(self.api.ui_settings, "units", "imperial")
        org, org_name = self.origin(now)
        self.origin_lbl.setText(f"Distances from {org_name}." if org else
                                "Set station.location (or a ground-station GPS) for distances.")
        for v, card in self.cards.items():
            tgt, what = self.target(v, now)
            fix = self.fixes.get(v)
            card.copy.setEnabled(tgt is not None)
            if not tgt:
                card.status.setText("NO FIX YET")
                card.where.setText("—")
                card.coords.setText("")
                card.detail.setText("")
                card.arrow.bearing = None
                card.arrow.update()
                continue
            age = now - fix["t"] if fix else None
            lost = age is not None and age >= LOST_S and v not in self.landed
            status = {"landed": "LANDED", "live": "LIVE", "predicted": "PREDICTED LANDING",
                      "last fix": "LAST FIX"}[what]
            if lost:
                status = f"SIGNAL LOST · {status}"
            card.status.setText(status)
            colr = theme.current().bad if lost else theme.current().ok
            card.status.setStyleSheet(f"font-weight:700;letter-spacing:1px;color:{colr}")
            if org:
                dist, brg = distance_bearing(org["lat"], org["lon"], tgt["lat"], tgt["lon"])
                card.where.setText(f"{fmt_distance(dist, units)}   ·   {brg:03.0f}° {compass(brg)}")
                card.arrow.bearing = brg
            else:
                card.where.setText("distance unknown")
                card.arrow.bearing = None
            card.arrow.update()
            card.coords.setText(fmt_coord(tgt["lat"], tgt["lon"], self.opts["coords"]))
            bits = []
            if fix:
                alt = fix.get("alt_agl")
                alt_s = "" if alt is None else (f" at {alt:.0f} m AGL" if units == "metric"
                                                else f" at {alt / 0.3048:,.0f} ft AGL")
                bits.append(f"GPS fix {fmt_age(age or 0)}{alt_s}")
            pred = self.predicted.get(v)
            if pred and what != "predicted" and v not in self.landed:
                bits.append(f"predicted landing {fmt_coord(pred['lat'], pred['lon'], self.opts['coords'])}"
                            f" ± {fmt_distance(pred.get('radius_m') or 0, units)}")
            elif what == "predicted":
                bits.append(f"± {fmt_distance(pred.get('radius_m') or 0, units)} (drift at last fix)")
            card.detail.setText("   ·   ".join(bits))
            if lost and v not in self._lost:
                self._lost.add(v)
                if self.opts["autosave"]:
                    self.save_files()

    def tick(self, visible: bool) -> None:
        for m in self.sub.drain():
            self.ingest(m.topic, m.data)
        if visible:
            self.refresh()
        else:  # still notice signal loss for auto-save while hidden
            now = time.time()
            for v, fix in self.fixes.items():
                if now - fix["t"] >= LOST_S and v not in self.landed and v not in self._lost:
                    self._lost.add(v)
                    if self.opts["autosave"]:
                        self.save_files()
