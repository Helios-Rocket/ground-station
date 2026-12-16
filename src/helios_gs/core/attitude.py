"""Vehicle attitude math shared by sources, simulators and displays.

Conventions (used everywhere in the ground station):

* **World frame: ENU** (x = East, y = North, z = Up), local to the launch site.
* **Body frame:** ``+Z`` = nose (the long axis, pointing up on the pad),
  ``+X`` = fin 1 / camera "up" reference, ``+Y`` = ``Z × X``.
* **Attitude quaternion** ``q = (w, x, y, z)`` rotates body vectors into ENU:
  ``v_enu = R(q) @ v_body``. Identity = on the pad, vertical, fin 1 east.
* **Rocket angles** (no gimbal lock at vertical, unlike yaw/pitch/roll):

  - ``tilt``: angle of the nose from vertical (0 = straight up, 90 = horizontal)
  - ``heading``: compass azimuth the nose leans toward (0 = N, 90 = E)
  - ``roll``: spin about the nose axis
  - ``pitch = 90 - tilt`` (elevation of the nose above the horizon)

The ``attitude.<source>`` bus topic carries ``{"q": [w,x,y,z], "tilt_deg",
"heading_deg", "roll_deg", "pitch_deg", "rates_dps"?, "source": "imu"|"tilt"|"velocity"}``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

Quat = tuple[float, float, float, float]
IDENTITY: Quat = (1.0, 0.0, 0.0, 0.0)


def q_mul(a: Sequence[float], b: Sequence[float]) -> Quat:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def q_conj(q: Sequence[float]) -> Quat:
    return (q[0], -q[1], -q[2], -q[3])


def q_normalize(q: Sequence[float]) -> Quat:
    n = math.sqrt(sum(c * c for c in q))
    if n < 1e-12:
        return IDENTITY
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def q_axis_angle(axis: Sequence[float], angle_rad: float) -> Quat:
    x, y, z = axis
    n = math.sqrt(x * x + y * y + z * z)
    if n < 1e-12:
        return IDENTITY
    s = math.sin(angle_rad / 2) / n
    return (math.cos(angle_rad / 2), x * s, y * s, z * s)


def q_rotate(q: Sequence[float], v: Sequence[float]) -> tuple[float, float, float]:
    """Rotate vector ``v`` (body) by ``q`` into the world frame."""
    w, x, y, z = q
    vx, vy, vz = v
    # v' = v + 2w(r×v) + 2 r×(r×v), r = (x, y, z)
    cx, cy, cz = y * vz - z * vy, z * vx - x * vz, x * vy - y * vx
    cx2, cy2, cz2 = y * cz - z * cy, z * cx - x * cz, x * cy - y * cx
    return (vx + 2 * (w * cx + cx2), vy + 2 * (w * cy + cy2), vz + 2 * (w * cz + cz2))


def q_matrix(q: Sequence[float]) -> np.ndarray:
    """3x3 rotation matrix (body -> world) for ``q``."""
    w, x, y, z = q_normalize(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])


def q_slerp(a: Sequence[float], b: Sequence[float], t: float) -> Quat:
    """Spherical interpolation (shortest path) between two attitudes."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    if dot < 0:
        b, dot = tuple(-c for c in b), -dot
    if dot > 0.9995:
        return q_normalize(tuple(x + t * (y - x) for x, y in zip(a, b, strict=True)))
    th = math.acos(dot)
    s = math.sin(th)
    wa, wb = math.sin((1 - t) * th) / s, math.sin(t * th) / s
    return tuple(wa * x + wb * y for x, y in zip(a, b, strict=True))  # type: ignore[return-value]


def from_tilt(tilt_deg: float, heading_deg: float, roll_deg: float = 0.0) -> Quat:
    """Attitude leaning ``tilt`` from vertical toward compass ``heading``, spun by ``roll``."""
    th, ps = math.radians(tilt_deg), math.radians(heading_deg)
    # Tilt axis: up × (horizontal direction of lean) = (-cos ψ, sin ψ, 0).
    q_tilt = q_axis_angle((-math.cos(ps), math.sin(ps), 0.0), th)
    q_roll = q_axis_angle((0.0, 0.0, 1.0), math.radians(roll_deg))
    return q_mul(q_tilt, q_roll)


def to_tilt(q: Sequence[float]) -> tuple[float, float, float]:
    """Inverse of :func:`from_tilt`: ``(tilt_deg, heading_deg, roll_deg)``.

    At (nearly) vertical, heading is undefined and reported as 0; the roll
    then carries the whole rotation about the vertical axis.
    """
    q = q_normalize(q)
    nx, ny, nz = q_rotate(q, (0.0, 0.0, 1.0))
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, nz))))
    heading = math.degrees(math.atan2(nx, ny)) % 360 if math.hypot(nx, ny) > 1e-9 else 0.0
    q_rest = q_mul(q_conj(from_tilt(tilt, heading, 0.0)), q)  # what's left is pure roll
    roll = math.degrees(2 * math.atan2(q_rest[3], q_rest[0]))
    roll = (roll + 180) % 360 - 180
    return tilt, heading, roll


def from_vector(direction: Sequence[float], roll_deg: float = 0.0) -> Quat:
    """Attitude with the nose along ``direction`` (ENU), e.g. the velocity vector."""
    e, n, u = direction
    h = math.hypot(e, n)
    tilt = math.degrees(math.atan2(h, u))
    heading = math.degrees(math.atan2(e, n)) % 360 if h > 1e-9 else 0.0
    return from_tilt(tilt, heading, roll_deg)


def attitude_message(q: Sequence[float], source: str, **extra: float | str | None) -> dict:
    """The standard ``attitude.<src>`` payload for quaternion ``q``."""
    q = q_normalize(q)
    tilt, heading, roll = to_tilt(q)
    msg = {"q": [round(c, 6) for c in q], "tilt_deg": round(tilt, 3),
           "heading_deg": round(heading, 3), "roll_deg": round(roll, 3),
           "pitch_deg": round(90.0 - tilt, 3), "source": source}
    msg.update({k: v for k, v in extra.items() if v is not None})
    return msg
