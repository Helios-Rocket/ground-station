"""Flight instruments: navball, 3D attitude view and arc gauges (pure QPainter + numpy).

No OpenGL: works on every OS, in remote desktops and in offscreen tests.
Everything renders only when its input changed and the widget is visible.
"""

from __future__ import annotations

import math
import time
from typing import Any

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core.attitude import q_matrix
from . import theme

# ----------------------------------------------------------------- navball
_TEXTURE: np.ndarray | None = None
TEX_W, TEX_H = 1024, 512


def navball_texture() -> np.ndarray:
    """Equirectangular navball skin (H x W x 3 uint8): sky/ground, pitch and heading lines."""
    global _TEXTURE
    if _TEXTURE is not None:
        return _TEXTURE
    img = QImage(TEX_W, TEX_H, QImage.Format.Format_RGB888)
    p = QPainter(img)
    sky = QLinearGradient(0, 0, 0, TEX_H / 2)
    sky.setColorAt(0, QColor("#0d3b66"))
    sky.setColorAt(1, QColor("#3d8bd9"))
    p.fillRect(QRectF(0, 0, TEX_W, TEX_H / 2), sky)
    gnd = QLinearGradient(0, TEX_H / 2, 0, TEX_H)
    gnd.setColorAt(0, QColor("#b8742c"))
    gnd.setColorAt(1, QColor("#5a3510"))
    p.fillRect(QRectF(0, TEX_H / 2, TEX_W, TEX_H / 2), gnd)

    def y_of(elev: float) -> float:
        return (90 - elev) / 180 * TEX_H

    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for e in range(-80, 90, 10):
        major = e % 30 == 0
        p.setPen(QPen(QColor(255, 255, 255, 200 if major else 110), 2 if major else 1))
        p.drawLine(QPointF(0, y_of(e)), QPointF(TEX_W, y_of(e)))
    p.setPen(QPen(QColor("#ffffff"), 4))
    p.drawLine(QPointF(0, y_of(0)), QPointF(TEX_W, y_of(0)))
    for a in range(0, 360, 15):
        x = a / 360 * TEX_W
        major = a % 45 == 0
        p.setPen(QPen(QColor(255, 255, 255, 170 if major else 90), 2 if major else 1))
        p.drawLine(QPointF(x, y_of(80)), QPointF(x, y_of(-80)))
    font = QFont()
    font.setPixelSize(20)
    font.setBold(True)
    p.setFont(font)
    names = {0: "N", 45: "NE", 90: "E", 135: "SE", 180: "S", 225: "SW", 270: "W", 315: "NW"}
    for a in range(0, 360, 45):
        x = a / 360 * TEX_W
        for e in (8, -8, 45, -45):
            p.setPen(QColor("#ffeb3b") if a % 90 == 0 else QColor("#ffffff"))
            p.drawText(QRectF(x - 30, y_of(e) - 12, 60, 24), Qt.AlignmentFlag.AlignCenter,
                       names.get(a, str(a)))
    font.setPixelSize(14)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    for e in (30, 60, -30, -60):
        for a in (22.5, 112.5, 202.5, 292.5):
            x = a / 360 * TEX_W
            p.drawText(QRectF(x - 20, y_of(e) - 10, 40, 20), Qt.AlignmentFlag.AlignCenter, f"{e:+d}")
    p.end()
    ptr = img.constBits()
    arr = np.frombuffer(ptr, dtype=np.uint8, count=img.sizeInBytes()).reshape(TEX_H, img.bytesPerLine())
    _TEXTURE = arr[:, : TEX_W * 3].reshape(TEX_H, TEX_W, 3).copy()
    return _TEXTURE


class NavballRenderer:
    """Renders the navball sphere for attitude ``q`` into an ARGB32 ``QImage``.

    Per pixel: view ray -> body vector -> world (ENU) via ``R(q)`` -> elevation/
    azimuth -> texture. Fully vectorized; ~2-4 ms for a 260 px ball.
    """

    def __init__(self, size: int):
        self.size = size
        s = size
        c = (s - 1) / 2
        yy, xx = np.mgrid[0:s, 0:s].astype(np.float32)
        u = (xx - c) / (s / 2)
        v = (c - yy) / (s / 2)
        r2 = u * u + v * v
        self.mask = r2 <= 1.0
        z = np.sqrt(np.clip(1.0 - r2, 0.0, 1.0))
        # Body axes for each screen pixel: screen up = +X (fin 1), right = +Y, out = +Z (nose).
        self.body = np.stack([v[self.mask], u[self.mask], z[self.mask]], axis=1)
        self.shade = (0.45 + 0.55 * z[self.mask])[:, None]
        edge = np.clip((1.0 - np.sqrt(r2[self.mask])) * s / 2, 0, 1)  # 1 px antialias
        self.alpha = (edge * 255).astype(np.uint8)
        self.out = np.zeros((s, s, 4), dtype=np.uint8)
        self.tex = navball_texture()

    def render(self, q: Any) -> QImage:
        world = self.body @ q_matrix(q).T  # (N, 3) ENU
        e, n, up = world[:, 0], world[:, 1], world[:, 2]
        elev = np.arcsin(np.clip(up, -1, 1))
        az = np.arctan2(e, n)
        ty = ((0.5 - elev / math.pi) * (TEX_H - 1)).astype(np.int32)
        tx = ((az / (2 * math.pi)) % 1.0 * (TEX_W - 1)).astype(np.int32)
        rgb = (self.tex[ty, tx] * self.shade).astype(np.uint8)
        o = self.out
        o[self.mask, 0] = rgb[:, 2]  # BGRA in memory for Format_ARGB32 (little endian)
        o[self.mask, 1] = rgb[:, 1]
        o[self.mask, 2] = rgb[:, 0]
        o[self.mask, 3] = self.alpha
        return QImage(o.data, self.size, self.size, self.size * 4, QImage.Format.Format_ARGB32)


class NavballWidget(QWidget):
    """Navball with fixed vehicle marker, prograde marker, roll bezel and readouts."""

    def __init__(self, accent: str = "#42a5f5", parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(140, 160)
        self.accent = QColor(accent)
        self.att: dict[str, Any] | None = None
        self.velocity: tuple[float, float, float] | None = None
        self._renderer: NavballRenderer | None = None
        self.max_px = 360
        self.render_ms = 0.0
        self.show_readouts = True

    def set_state(self, att: dict[str, Any] | None, velocity: tuple[float, float, float] | None) -> None:
        self.att, self.velocity = att, velocity
        self.update()

    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        text_h = 34 if self.show_readouts else 0
        top = 14  # status tag strip (TILT ONLY / STALE ...)
        side = max(40, min(self.width(), self.height() - text_h - top) - 16)
        px = min(side, self.max_px)
        if self._renderer is None or self._renderer.size != px:
            self._renderer = NavballRenderer(px)
        cx, cy = self.width() / 2, top + (self.height() - text_h - top) / 2
        rect = QRectF(cx - side / 2, cy - side / 2, side, side)
        # Bezel
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0b0f14"))
        p.drawEllipse(rect.adjusted(-8, -8, 8, 8))
        att = self.att
        if att and att.get("q"):
            t0 = time.perf_counter()
            img = self._renderer.render(att["q"])
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(rect, img)
            self.render_ms = (time.perf_counter() - t0) * 1000
            self._draw_prograde(p, rect, att)
        else:
            p.setBrush(QColor("#1b222c"))
            p.drawEllipse(rect)
            p.setPen(QColor("#6b7785"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "NO ATTITUDE")
        # Glass highlight
        g = QRadialGradient(QPointF(cx - side * 0.2, cy - side * 0.25), side * 0.7)
        g.setColorAt(0, QColor(255, 255, 255, 40))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(g))
        p.setPen(QPen(self.accent, 2))
        p.drawEllipse(rect)
        # Roll ticks on the bezel (fixed), pointer = current roll.
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        r = side / 2 + 4
        for a in range(0, 360, 30):
            ra = math.radians(a)
            p.drawLine(QPointF(cx + math.sin(ra) * r, cy - math.cos(ra) * r),
                       QPointF(cx + math.sin(ra) * (r + 4), cy - math.cos(ra) * (r + 4)))
        if att and att.get("roll_deg") is not None and not att.get("tilt_only"):
            ra = math.radians(att["roll_deg"])
            tip = QPointF(cx + math.sin(ra) * (r - 2), cy - math.cos(ra) * (r - 2))
            p.setBrush(self.accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(tip, 4, 4)
        # Fixed vehicle marker (the nose).
        p.setPen(QPen(QColor("#ffca28"), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        w = side * 0.12
        p.drawPolyline(QPolygonF([QPointF(cx - w, cy), QPointF(cx - w * 0.4, cy),
                                  QPointF(cx - w * 0.2, cy + w * 0.3), QPointF(cx, cy),
                                  QPointF(cx + w * 0.2, cy + w * 0.3), QPointF(cx + w * 0.4, cy),
                                  QPointF(cx + w, cy)]))
        p.drawPoint(QPointF(cx, cy))
        if self.show_readouts:
            self._readouts(p, att, min(self.width(), side + 90))
        if att and (att.get("tilt_only") or att.get("estimated") or att.get("stale")):
            tag = ("TILT ONLY" if att.get("tilt_only") else "STALE" if att.get("stale")
                   else "EST. FROM VELOCITY")
            f = QFont()
            f.setPointSize(7)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#ffb74d"))
            p.drawText(QRectF(0, 2, self.width(), 14), Qt.AlignmentFlag.AlignHCenter, tag)
        p.end()

    def _draw_prograde(self, p: QPainter, rect: QRectF, att: dict[str, Any]) -> None:
        v = self.velocity
        if not v or math.hypot(*v) < 5:
            return
        m = q_matrix(att["q"])
        b = m.T @ (np.array(v) / math.hypot(*v))  # velocity in body axes
        for sign, col in ((1, QColor("#69f0ae")), (-1, QColor("#ff8a65"))):
            bx, by, bz = sign * b
            if bz <= 0:
                continue  # on the far side of the ball
            c = QPointF(rect.center().x() + by * rect.width() / 2, rect.center().y() - bx * rect.height() / 2)
            p.setPen(QPen(col, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 7, 7)
            if sign > 0:
                for dx, dy in ((0, -1), (-1, 0), (1, 0)):
                    p.drawLine(c + QPointF(dx * 7, dy * 7), c + QPointF(dx * 12, dy * 12))
            else:
                p.drawLine(c + QPointF(-5, -5), c + QPointF(5, 5))
                p.drawLine(c + QPointF(-5, 5), c + QPointF(5, -5))

    def _readouts(self, p: QPainter, att: dict[str, Any] | None, width: float) -> None:
        f = QFont()
        f.setPointSize(9)
        f.setBold(True)
        p.setFont(f)
        y = self.height() - 30
        cols = (("PITCH", att.get("pitch_deg") if att else None),
                ("HDG", None if not att or att.get("tilt_only") else att.get("heading_deg")),
                ("ROLL", None if not att or att.get("tilt_only") else att.get("roll_deg")))
        w = width / 3
        x0 = (self.width() - width) / 2
        for i, (k, v) in enumerate(cols):
            p.setPen(QColor("#8a96a3"))
            p.drawText(QRectF(x0 + i * w, y, w, 14), Qt.AlignmentFlag.AlignHCenter, k)
            p.setPen(QColor("#ffffff"))
            p.drawText(QRectF(x0 + i * w, y + 14, w, 16), Qt.AlignmentFlag.AlignHCenter,
                       "—" if v is None else f"{v:.0f}°")


# ---------------------------------------------------------------- 3D rocket
def _ring(z: float, r: float, n: int) -> np.ndarray:
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.stack([np.cos(a) * r, np.sin(a) * r, np.full(n, z)], axis=1)


def rocket_mesh(kind: str = "sustainer") -> tuple[np.ndarray, list[tuple[list[int], str]]]:
    """Vertices (N x 3, body frame, +Z nose) and faces (vertex indices, part)."""
    n = 16
    verts: list[np.ndarray] = []
    faces: list[tuple[list[int], str]] = []

    def add(vs: np.ndarray) -> int:
        start = sum(len(v) for v in verts)
        verts.append(vs)
        return start

    if kind == "booster":
        r, z0, z1, nose = 0.65, -3.5, 3.5, None
    else:
        r, z0, z1, nose = 0.5, -4.5, 3.0, 2.6
    rings = [z0, (z0 + z1) / 2, z1]
    idx = [add(_ring(z, r, n)) for z in rings]
    for a, b in zip(idx, idx[1:], strict=False):
        for i in range(n):
            faces.append(([a + i, a + (i + 1) % n, b + (i + 1) % n, b + i], "body"))
    bottom = add(np.array([[0, 0, z0]]))
    for i in range(n):
        faces.append(([bottom, idx[0] + (i + 1) % n, idx[0] + i], "base"))
    if nose:
        prev = idx[-1]
        for frac in (0.35, 0.65, 0.88):
            nr = r * math.cos(frac * math.pi / 2) ** 0.8
            cur = add(_ring(z1 + nose * frac, nr, n))
            for i in range(n):
                faces.append(([prev + i, prev + (i + 1) % n, cur + (i + 1) % n, cur + i], "nose"))
            prev = cur
        tip = add(np.array([[0, 0, z1 + nose]]))
        for i in range(n):
            faces.append(([prev + i, prev + (i + 1) % n, tip], "nose"))
    else:  # booster: open interstage ring at the top
        top = add(np.array([[0, 0, z1]]))
        for i in range(n):
            faces.append(([top, idx[-1] + i, idx[-1] + (i + 1) % n], "interstage"))
    nfins = 4 if kind == "booster" else 3
    span, root, tipc = (1.1, 2.4, 1.0) if kind == "booster" else (0.9, 1.8, 0.8)
    for k in range(nfins):
        a = 2 * math.pi * k / nfins
        ca, sa = math.cos(a), math.sin(a)
        pts = np.array([[r * ca, r * sa, z0], [r * ca, r * sa, z0 + root],
                        [(r + span) * ca, (r + span) * sa, z0 + tipc * 0.6],
                        [(r + span) * ca, (r + span) * sa, z0 - 0.2]])
        s = add(pts)
        faces.append(([s, s + 1, s + 2, s + 3], "fin"))
        faces.append(([s + 3, s + 2, s + 1, s], "fin"))
    return np.concatenate(verts), faces


PART_COLORS = {"body": (236, 239, 241), "nose": None, "fin": None, "base": (40, 40, 44),
               "interstage": (60, 60, 64)}


class Rocket3DWidget(QWidget):
    """Shaded rocket in a small 3D scene: ground grid, compass, shadow, velocity arrow.

    Camera: ``world`` (fixed, from the south-east), ``chase`` (behind the
    vehicle's heading) or drag with the mouse to orbit.
    """

    def __init__(self, kind: str = "sustainer", accent: str = "#42a5f5", parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(160, 160)
        self.kind = kind
        self.accent = QColor(accent)
        self.verts, self.faces = rocket_mesh(kind)
        self.face_idx = [np.array(f) for f, _ in self.faces]
        self.cam_az, self.cam_el = 225.0, 18.0
        self.camera = "world"
        self.att: dict[str, Any] | None = None
        self.velocity: tuple[float, float, float] | None = None
        self.alt_m = 0.0
        self.burning = False
        self._drag: QPointF | None = None
        self.render_ms = 0.0

    def set_state(self, att: dict[str, Any] | None, velocity: tuple[float, float, float] | None,
                  alt_m: float = 0.0, burning: bool = False) -> None:
        self.att, self.velocity, self.alt_m, self.burning = att, velocity, alt_m or 0.0, burning
        self.update()

    def _view(self) -> np.ndarray:
        az = self.cam_az
        if self.camera == "chase" and self.att:
            az = (self.att.get("heading_deg") or 0.0) + 180.0
        a, e = math.radians(az), math.radians(self.cam_el)
        fwd = -np.array([math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)])
        right = np.cross(fwd, [0, 0, 1.0])
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        return np.stack([right, up, -fwd])  # rows: screen x, screen y, toward camera

    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        t0 = time.perf_counter()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        # Sky darkens with altitude (black above ~25 km).
        k = max(0.0, min(1.0, self.alt_m / 25000.0))
        top = QColor.fromRgbF(0.05 * (1 - k), 0.25 * (1 - k) + 0.02, 0.55 * (1 - k) + 0.05)
        bot = QColor.fromRgbF(0.45 * (1 - k) + 0.05, 0.62 * (1 - k) + 0.06, 0.85 * (1 - k) + 0.1)
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, top)
        g.setColorAt(1, bot)
        p.fillRect(self.rect(), g)
        view = self._view()
        scale = min(w, h) / 14.0
        cx, cy = w / 2, h / 2 + scale * 0.5

        def proj(pts: np.ndarray) -> np.ndarray:
            v = pts @ view.T
            return np.stack([cx + v[:, 0] * scale, cy - v[:, 1] * scale, v[:, 2]], axis=1)

        self._ground(p, proj)
        m = q_matrix(self.att["q"]) if self.att and self.att.get("q") else np.eye(3)
        world = self.verts @ m.T
        # Shadow: project onto the ground plane (z = -6) straight down.
        shadow = world.copy()
        shadow[:, 2] = -6.0
        sp = proj(shadow)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        for f in self.face_idx:
            p.drawPolygon(QPolygonF([QPointF(*sp[i, :2]) for i in f]))
        sc = proj(world)
        light = np.array([0.4, -0.3, 0.85])
        light /= np.linalg.norm(light)
        cam_dir = view[2]
        order = []
        for fi, f in enumerate(self.face_idx):
            pts = world[f]
            nrm = np.cross(pts[1] - pts[0], pts[2] - pts[0])
            nn = np.linalg.norm(nrm)
            if nn < 1e-9:
                continue
            nrm /= nn
            if nrm @ cam_dir < 0 and self.faces[fi][1] != "fin":
                continue  # back face
            order.append((sc[f, 2].mean(), fi, abs(nrm @ light)))
        order.sort()
        nose_rgb = (self.accent.red(), self.accent.green(), self.accent.blue())
        for _, fi, lum in order:
            part = self.faces[fi][1]
            base = PART_COLORS.get(part) or nose_rgb
            if part == "fin":
                base = tuple(int(c * 0.8) for c in nose_rgb)
            s = 0.35 + 0.65 * lum
            col = QColor(int(base[0] * s), int(base[1] * s), int(base[2] * s))
            p.setBrush(col)
            p.setPen(QPen(col.darker(115), 0.6))
            p.drawPolygon(QPolygonF([QPointF(*sc[i, :2]) for i in self.face_idx[fi]]))
        if self.burning:
            tail = np.array([[0, 0, -4.5 if self.kind != "booster" else -3.5]]) @ m.T
            flame_tip = np.array([[0, 0, -9.0 if self.kind != "booster" else -8.0]]) @ m.T
            a, b = proj(tail)[0], proj(flame_tip)[0]
            fg = QLinearGradient(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
            fg.setColorAt(0, QColor(255, 250, 200, 240))
            fg.setColorAt(0.4, QColor(255, 160, 40, 200))
            fg.setColorAt(1, QColor(255, 60, 0, 0))
            p.setBrush(QBrush(fg))
            p.setPen(Qt.PenStyle.NoPen)
            d = QPointF(b[0] - a[0], b[1] - a[1])
            nrm = QPointF(-d.y(), d.x())
            ln = math.hypot(nrm.x(), nrm.y()) or 1
            nrm = nrm * (scale * 0.45 / ln)
            p.drawPolygon(QPolygonF([QPointF(a[0], a[1]) + nrm, QPointF(b[0], b[1]),
                                     QPointF(a[0], a[1]) - nrm]))
        self._velocity_arrow(p, proj)
        self._hud(p)
        p.end()
        self.render_ms = (time.perf_counter() - t0) * 1000

    def _ground(self, p: QPainter, proj: Any) -> None:
        z = -6.0
        p.setPen(QPen(QColor(255, 255, 255, 45), 1))
        for i in range(-8, 9, 2):
            a = proj(np.array([[i, -8, z], [i, 8, z]], dtype=float))
            b = proj(np.array([[-8, i, z], [8, i, z]], dtype=float))
            p.drawLine(QPointF(*a[0, :2]), QPointF(*a[1, :2]))
            p.drawLine(QPointF(*b[0, :2]), QPointF(*b[1, :2]))
        f = QFont()
        f.setPointSize(8)
        f.setBold(True)
        p.setFont(f)
        for txt, vec in (("N", (0, 9, z)), ("E", (9, 0, z)), ("S", (0, -9, z)), ("W", (-9, 0, z))):
            q = proj(np.array([vec], dtype=float))[0]
            p.setPen(QColor("#ffeb3b") if txt == "N" else QColor(255, 255, 255, 170))
            p.drawText(QRectF(q[0] - 10, q[1] - 8, 20, 16), Qt.AlignmentFlag.AlignCenter, txt)

    def _velocity_arrow(self, p: QPainter, proj: Any) -> None:
        v = self.velocity
        if not v or math.hypot(*v) < 5:
            return
        d = np.array(v) / math.hypot(*v) * 6.5
        a, b = proj(np.array([[0, 0, 0], d]))
        p.setPen(QPen(QColor("#69f0ae"), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
        ang = math.atan2(b[1] - a[1], b[0] - a[0])
        for da in (2.6, -2.6):
            p.drawLine(QPointF(b[0], b[1]),
                       QPointF(b[0] + 9 * math.cos(ang + da), b[1] + 9 * math.sin(ang + da)))

    def _hud(self, p: QPainter) -> None:
        att = self.att
        f = QFont()
        f.setPointSize(8)
        p.setFont(f)
        p.setPen(QColor(255, 255, 255, 200))
        if att:
            src = att.get("source", "")
            txt = f"tilt {att.get('tilt_deg', 0):.1f}°   {src}"
            p.drawText(QRectF(6, self.height() - 18, self.width() - 12, 14), Qt.AlignmentFlag.AlignLeft, txt)
        cam = "CHASE" if self.camera == "chase" else "WORLD"
        p.drawText(QRectF(6, 4, self.width() - 12, 14), Qt.AlignmentFlag.AlignRight, f"{cam} CAM  (drag)")

    # orbit with the mouse
    def mousePressEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        self._drag = ev.position()

    def mouseMoveEvent(self, ev: Any) -> None:  # noqa: N802 - Qt API
        if self._drag is None:
            return
        d = ev.position() - self._drag
        self._drag = ev.position()
        self.cam_az = (self.cam_az - d.x() * 0.5) % 360
        self.cam_el = max(-10.0, min(85.0, self.cam_el + d.y() * 0.4))
        self.camera = "world"
        self.update()

    def mouseReleaseEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        self._drag = None


# -------------------------------------------------------------------- gauge
class ArcGauge(QWidget):
    """Modern 270° arc gauge with warning/danger bands and a peak marker."""

    def __init__(self, label: str, unit: str = "", lo: float = 0.0, hi: float = 100.0,
                 accent: str = "#42a5f5", decimals: int = 0, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(110, 110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)  # fill the cell
        self.label, self.unit, self.lo, self.hi = label, unit, lo, hi
        self.accent = QColor(accent)
        self.decimals = decimals
        self.value: float | None = None
        self.peak: float | None = None
        self.warn: float | None = None
        self.danger: float | None = None
        self.show_peak = True
        self.subtitle = ""

    def set_value(self, v: float | None) -> None:
        if v is not None and (self.peak is None or v > self.peak):
            self.peak = v
        if v != self.value:
            self.value = v
            self.update()

    def reset_peak(self) -> None:
        self.peak = None
        self.update()

    def _frac(self, v: float) -> float:
        return max(0.0, min(1.0, (v - self.lo) / ((self.hi - self.lo) or 1.0)))

    @staticmethod
    def _fit(px: float, text: str, max_w: float, bold: bool = False, spacing: float = 0.0) -> QFont:
        """A font of at most ``px`` pixels in which ``text`` fits ``max_w`` (never below 7 px)."""
        f = QFont()
        f.setBold(bold)
        if spacing:
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
        size = max(7, int(px))
        while True:
            f.setPixelSize(size)
            if size <= 7 or QFontMetrics(f).horizontalAdvance(text) <= max_w:
                return f
            size -= 1

    def _text(self, p: QPainter, rect: QRectF, text: str, font: QFont, color: QColor,
              align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignCenter) -> None:
        p.setFont(font)
        p.setPen(color)
        p.drawText(rect, align, text)

    def paintEvent(self, _ev: Any) -> None:  # noqa: N802 - Qt API
        """A ring with the value inside and the name in its open bottom; or, in a cell much wider
        than tall, a tile: the ring at the left, the name and a big value beside it. Every text
        is sized to fit its own space, so nothing overlaps however small the gauge gets."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        tile = w >= h * 1.9
        side = (h - 6) if tile else (min(w, h) - 6)
        thick = max(4.0, side * 0.09)
        left = 4 if tile else (w - side) / 2
        rect = QRectF(left + thick / 2, (h - side) / 2 + thick / 2, side - thick, side - thick)
        self._arcs(p, rect, thick)
        v = self.value
        txt = "—" if v is None else f"{v:,.{self.decimals}f}"
        vcol = theme.color("text") if v is not None else theme.color("faint")
        name = self.label.upper()
        c, r = rect.center(), rect.width() / 2
        if tile:
            x0 = rect.right() + thick + 8
            tw = max(10.0, w - x0 - 4)
            head, foot = name, (f"{self.unit}  ·  {self.subtitle}" if self.subtitle else self.unit)
            hf = self._fit(h * 0.17, head, tw, bold=True, spacing=1.0)
            vf = self._fit(h * 0.42, txt, tw * 0.98, bold=True)
            uf = self._fit(h * 0.14, foot, tw)
            hh, vh, uh = (QFontMetrics(f).height() for f in (hf, vf, uf))
            y = (h - (hh + vh + uh)) / 2
            self._text(p, QRectF(x0, y, tw, hh), head, hf, self.accent, Qt.AlignmentFlag.AlignLeft)
            self._text(p, QRectF(x0, y + hh, tw, vh), txt, vf, vcol, Qt.AlignmentFlag.AlignLeft)
            self._text(p, QRectF(x0, y + hh + vh, tw, uh), foot, uf, theme.color("muted"),
                       Qt.AlignmentFlag.AlignLeft)
            p.end()
            return
        inner = 2 * (r - thick * 0.6)  # the room inside the ring
        vf = self._fit(side * 0.24, txt, inner * 0.84, bold=True)
        vh = QFontMetrics(vf).height()
        self._text(p, QRectF(c.x() - r, c.y() - vh * 0.62, 2 * r, vh), txt, vf, vcol)
        uf = self._fit(side * 0.1, self.unit, inner * 0.6)
        uh = QFontMetrics(uf).height()
        self._text(p, QRectF(c.x() - r, c.y() + vh * 0.38, 2 * r, uh), self.unit, uf, theme.color("muted"))
        if self.subtitle:  # the stage, small, above the value
            sf = self._fit(side * 0.085, self.subtitle, inner * 0.62)
            sh = QFontMetrics(sf).height()
            self._text(p, QRectF(c.x() - r, c.y() - vh * 0.62 - sh, 2 * r, sh), self.subtitle, sf,
                       theme.color("faint"))
        gap_w = 2 * r * math.sin(math.radians(45)) + thick * 0.5  # the ring's open bottom
        lf = self._fit(side * 0.1, name, gap_w * 0.95, bold=True, spacing=1.0)
        lh = QFontMetrics(lf).height()
        y = min(c.y() + r * 0.72, h - lh - 1)
        self._text(p, QRectF(c.x() - gap_w, y, 2 * gap_w, lh), name, lf, self.accent)
        p.end()

    def _arcs(self, p: QPainter, rect: QRectF, thick: float) -> None:
        start, span = 225.0, -270.0  # Qt angles: counter-clockwise from 3 o'clock
        p.setPen(QPen(theme.color("track"), thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(rect, int(start * 16), int(span * 16))
        for thr, col in ((self.warn, QColor(255, 193, 7, 110)), (self.danger, QColor(244, 67, 54, 140))):
            if thr is None:
                continue
            f = self._frac(thr)
            p.setPen(QPen(col, thick * 0.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            p.drawArc(rect.adjusted(-thick * 0.75, -thick * 0.75, thick * 0.75, thick * 0.75),
                      int((start + span * f) * 16), int(span * (1 - f) * 16))
        v = self.value
        if v is not None:
            col = self.accent
            if self.danger is not None and v >= self.danger:
                col = QColor("#f44336")
            elif self.warn is not None and v >= self.warn:
                col = QColor("#ffc107")
            f = self._frac(v)
            p.setPen(QPen(col, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if f > 0.002:
                p.drawArc(rect, int(start * 16), int(span * f * 16))
        if self.show_peak and self.peak is not None:
            a = math.radians(start + span * self._frac(self.peak))
            c = rect.center()
            r0, r1 = rect.width() / 2 - thick * 0.7, rect.width() / 2 + thick * 0.7
            p.setPen(QPen(theme.color("text"), 2))
            p.drawLine(QPointF(c.x() + math.cos(a) * r0, c.y() - math.sin(a) * r0),
                       QPointF(c.x() + math.cos(a) * r1, c.y() - math.sin(a) * r1))


