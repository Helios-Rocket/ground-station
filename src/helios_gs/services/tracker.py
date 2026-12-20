"""Antenna tracker control: device plugin + auto-aim service.

``tracker`` (one per physical tracker, e.g. ``tracker_a`` / ``tracker_b``)
    Owns the serial link, encodes commands with a swappable
    :class:`~helios_gs.protocols.tracker.TrackerCodec`, decodes feedback, and
    publishes ``tracker.<name>`` state::

        {"az", "el", "device_state", "mode": "manual"|"auto", "target": [az, el],
         "location": {"lat", "lon", "alt_m"} | None, "last_ack", "last_error", "connected",
         "device_target": [az, el] | None, "device_id": {...} | None, "settings": {key: value},
         "north": deg, "el0": deg, "zero": {"az", "el", "pad", "time"} | None,
         "pan", "tilt": servo angles from the zero, "invert": {"az": bool, "el": bool},
         "pad": {"az", "el", "range_m"} | None, "nudge": [daz, del]}

    ``nudge`` is the operator's live offset from the rocket (lag, pointing error), added to
    every auto-aim point; changing it re-aims at once.

    **The station does the geometry; the tracker only sets servo angles.** Every move is an
    AXES command (pan, tilt), so the firmware stays simple and nothing is lost when it resets
    (the ESP32 resets whenever its port opens). From the servo angles the tracker reports:
    ``pan = ±servo pan`` and ``tilt = ±servo tilt`` (the signs are ``invert``, for a servo
    mounted the other way round), ``az = pan + north``, ``el = tilt + el0``. A ``zero``
    ("it points at az/el now") sets ``north`` and ``el0``. ``pad`` is the look angle from the
    tracker to ``station.pad``.

    Commands (``cmd.<name>``): ``enable``, ``disable``, ``home``, ``reset``,
    ``status``, ``stop``, ``hello``, ``config``, ``save``, ``point`` (az, el[,
    auto]), ``axes`` (pan, tilt), ``jog`` (daz, del), ``zero`` (az, el), ``zero_pad`` (it points at the pad
    now), ``set_invert`` (az / el: bool), ``nudge`` (daz, del), ``setting`` (key[, value]),
    ``set_mode`` (mode), ``set_location`` (lat, lon, alt_m), ``raw`` (text).

    **Manual override:** a ``point`` *without* ``auto: true``, ``axes``, a ``jog`` or a
    ``stop`` switches the tracker to manual mode, so auto-aim can never fight
    an operator. Auto points are ignored unless the tracker is in ``auto`` mode.

``autoaim``
    Subscribes to ``position.*`` topics, picks the freshest fix, converts it to
    azimuth/elevation from each tracker's location (WGS84 via pymap3d), and
    sends rate-limited ``point`` commands to trackers in ``auto`` mode.
"""

from __future__ import annotations

import importlib
import time
from typing import Any

import pymap3d
from pydantic import BaseModel

from ..core.config import GeoPoint
from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin
from ..protocols.tracker import TrackerCodec, clamp_el, normalize_az
from ..sources.serial_base import SerialOptions, SerialSource


def load_codec(spec: str) -> TrackerCodec:
    if spec in ("", "default", "placeholder"):
        return TrackerCodec()
    mod, _, cls = spec.partition(":")
    return getattr(importlib.import_module(mod), cls)()


class TrackerOptions(SerialOptions):
    codec: str = "default"
    #: Fixed tracker location. Falls back to ``station.location`` if omitted.
    location: GeoPoint | None = None
    #: Optionally take the location from a GPS topic (e.g. ``position.fw.gs``).
    location_topic: str | None = None
    #: Added to computed azimuth (mechanical alignment correction), degrees.
    az_offset: float = 0.0
    #: Every command's elevation is clamped to these (the servos turn -180..180).
    el_min: float = -180.0
    el_max: float = 180.0
    start_mode: str = "manual"
    stale_after_s: float = 2.0
    #: Largest nudge (operator offset from the rocket, the drag pad), degrees each way.
    nudge_max_deg: float = 20.0
    #: Servo polarity: True = that servo turns the other way (positive commands go negative).
    invert_az: bool = False
    invert_el: bool = False
    #: Send STATUS this often (s) so the tracker's link watchdog knows we are
    #: here (it stops moving after its ``link_timeout``). 0 = off.
    heartbeat_s: float = 1.0


@register_plugin("tracker")
class TrackerDevice(SerialSource):
    """Antenna tracker over USB serial: enable/disable/home/reset/point + az/el feedback."""

    Options = TrackerOptions
    publishes = ("tracker.<name>", "raw.<name>", "frame.<name>")

    def __init__(self, *a: Any, **kw: Any):
        super().__init__(*a, **kw)
        self.codec = load_codec(self.opts.codec)
        loc = self.opts.location or getattr(self.ctx.station, "location", None)
        self.state: dict[str, Any] = {
            "az": None, "el": None, "device_state": "unknown", "mode": self.opts.start_mode,
            "target": None, "location": loc.model_dump() if loc else None,
            "last_ack": None, "last_error": None, "connected": False,
            "device_target": None, "device_id": None, "settings": {},
            "north": 0.0, "el0": 0.0, "zero": None, "pad": None, "pan": None, "tilt": None,
            "invert": {"az": self.opts.invert_az, "el": self.opts.invert_el},
            "nudge": [0.0, 0.0], "nudge_max": self.opts.nudge_max_deg,
        }
        self._last_auto: tuple[float, float] | None = None  # the rocket, before offsets
        self._pad_angles()
        self._last_tx = 0.0

    # ---------------------------------------------------------------- lifecycle
    def on_start(self) -> None:
        super().on_start()
        if self.opts.location_topic:
            self.subscribe(self.opts.location_topic, handler=self._on_location, maxsize=100)
        self._publish_state()

    def on_connect(self) -> None:
        self.state["connected"] = True
        self.state["device_id"] = None
        super().on_connect()
        self.write(self.codec.hello())
        self._publish_state()

    def write(self, data: bytes) -> None:
        super().write(data)
        self._last_tx = time.monotonic()

    def _on_location(self, msgs: list[Message]) -> None:
        if self.opts.location is not None:
            return  # a configured location always wins
        d = msgs[-1].data
        self.state["location"] = {"lat": d["lat"], "lon": d["lon"], "alt_m": d["alt_m"]}
        self._pad_angles()
        self._publish_state()

    def _pad_angles(self) -> None:
        pad = getattr(self.ctx.station, "pad", None)
        loc = self.state["location"]
        if pad is None or loc is None:
            self.state["pad"] = None
            return
        az, el, rng = look_angles(pad.model_dump(), loc)
        self.state["pad"] = {"az": round(az, 3), "el": round(el, 3), "range_m": round(rng, 1)}

    # ----------------------------------------------------------------- geometry
    def _signs(self) -> tuple[float, float]:
        inv = self.state["invert"]
        return (-1.0 if inv["az"] else 1.0), (-1.0 if inv["el"] else 1.0)

    def _from_servos(self, s_pan: float, s_tilt: float) -> tuple[float, float, float, float]:
        """Servo angles (as the tracker reports them) -> pan, tilt, az, el."""
        sa, se = self._signs()
        pan, tilt = sa * _wrap180(s_pan), se * s_tilt
        return pan, tilt, normalize_az(pan + self.state["north"]), tilt + self.state["el0"]

    def _drive(self, pan: float, tilt: float) -> None:
        """Move to pan/tilt from the zero; the target follows."""
        sa, se = self._signs()
        self.state["target"] = [round(normalize_az(pan + self.state["north"]), 3),
                                round(tilt + self.state["el0"], 3)]
        self.write(self.codec.axes(sa * pan, se * tilt))

    def _point(self, az: float, el: float) -> None:
        self._drive(_wrap180(az - self.state["north"]), el - self.state["el0"])

    def _zero(self, az: float, el: float, pad: bool = False) -> None:
        """"It points at az/el right now": sets north and el0 (kept across tracker resets)."""
        pan, tilt = self.state["pan"] or 0.0, self.state["tilt"] or 0.0
        self.state["north"] = round(normalize_az(az - pan), 3)
        self.state["el0"] = round(el - tilt, 3)
        self.state["az"], self.state["el"] = round(normalize_az(az), 3), round(el, 3)
        self.state["zero"] = {"az": round(az, 3), "el": round(el, 3), "pad": pad, "time": time.time()}
        if self.state["target"] is not None:  # the same servo angles, now named in the new frame
            self.state["target"] = [self.state["az"], self.state["el"]]

    def _publish_state(self) -> None:
        self.state["connected"] = self.connected.is_set()
        self.publish("tracker", dict(self.state))

    # ----------------------------------------------------------------- feedback
    def parse_frame(self, frame: bytes) -> None:
        d = self.codec.decode(frame.decode("ascii", "replace"))
        if d is None:
            return
        if d["type"] == "pos":
            pan, tilt, az, el = self._from_servos(d["az"], d["el"])
            self.state.update(pan=round(pan, 3), tilt=round(tilt, 3), az=round(az, 3), el=round(el, 3))
            if "state" in d:
                self.state["device_state"] = d["state"]
            if "device_target" in d:
                _, _, taz, tel = self._from_servos(*d["device_target"])
                self.state["device_target"] = [round(taz, 3), round(tel, 3)]
            self.mark_data()
        elif d["type"] == "id":
            self.state["device_id"] = {k: v for k, v in d.items() if k != "type"}
            self.log.info("tracker: %s", " ".join(str(v) for v in self.state["device_id"].values()))
        elif d["type"] == "cfg":
            self.state["settings"] = {**self.state["settings"], d["key"]: d["value"]}
        elif d["type"] == "comment":
            return
        elif d["type"] == "ack":
            self.state["last_ack"] = d["command"]
        elif d["type"] == "error":
            self.state["last_error"] = d["text"]
            self.count("device_errors")
            self.log.warning("tracker error: %s", d["text"])
        self._publish_state()

    def _update_health(self) -> None:
        hb = self.opts.heartbeat_s
        if hb > 0 and time.monotonic() - self._last_tx >= hb and self.connected.is_set():
            try:
                self.write(self.codec.status())
            except ConnectionError:
                pass
        super()._update_health()
        if self.status.state is State.OK:
            s = self.state
            self.status.detail = f"az {s['az']:.1f} el {s['el']:.1f} [{s['mode']}]"

    # ----------------------------------------------------------------- commands
    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        codec = self.codec
        if c == "point":
            auto = bool(cmd.get("auto"))
            if auto and (self.state["mode"] != "auto"
                         or self.state["device_state"] == "disabled"):
                # Manual mode, or motors off: auto-aim must not spam the device.
                self.count("auto_points_ignored")
                return
            if not auto:
                self.state["mode"] = "manual"  # operator override
            az, el = float(cmd["az"]), float(cmd["el"])
            if auto:  # the rocket, plus the alignment correction and the operator's nudge
                self._last_auto = (az, el)
                az += self.opts.az_offset + self.state["nudge"][0]
                el += self.state["nudge"][1]
            az = normalize_az(az)
            el = clamp_el(el, self.opts.el_min, self.opts.el_max)
            self._point(az, el)
            self.count("points_sent")
        elif c in ("enable", "disable", "home", "reset", "status", "stop", "hello",
                   "config", "save"):
            if c == "stop":
                self.state["mode"] = "manual"  # or auto-aim would start it again
            if c == "home":  # both servos to 0: the zero
                self.state["target"] = [self.state["north"], self.state["el0"]]
            self.write(getattr(codec, c)())
        elif c == "jog":
            self.state["mode"] = "manual"
            az, el = self.state["target"] or (self.state["az"] or 0.0, self.state["el"] or 0.0)
            self._point(az + float(cmd.get("daz", 0.0)),
                        clamp_el(el + float(cmd.get("del", 0.0)), self.opts.el_min, self.opts.el_max))
        elif c == "axes":  # pan, tilt from the zero (the sliders)
            self.state["mode"] = "manual"
            self._drive(float(cmd["pan"]), float(cmd["tilt"]))
        elif c == "nudge":
            lim = self.opts.nudge_max_deg
            self.state["nudge"] = [round(max(-lim, min(lim, float(cmd.get(k, 0.0)))), 2)
                                   for k in ("daz", "del")]
            if self.state["mode"] == "auto" and self._last_auto is not None \
                    and self.state["device_state"] != "disabled":
                self.handle_command({"cmd": "point", "az": self._last_auto[0],
                                     "el": self._last_auto[1], "auto": True})  # re-aim now
                return
        elif c == "set_invert":
            for k in ("az", "el"):
                if cmd.get(k) is not None:
                    self.state["invert"][k] = bool(cmd[k])
            self.log.info("invert -> %s", self.state["invert"])
            if self.state["target"] is not None and self.connected.is_set():
                self._point(*self.state["target"])  # go where it was meant to, the right way round
        elif c == "zero":
            self._zero(float(cmd["az"]), float(cmd["el"]))
        elif c == "zero_pad":
            pad = self.state["pad"]
            if pad is None:
                raise ValueError("no pad look angle: set station.pad and the tracker's location")
            self._zero(pad["az"], pad["el"], pad=True)
        elif c == "setting":  # tracker setting: {"key", "value"}; no value = read it
            if cmd.get("value") is None:
                self.write(codec.get(str(cmd["key"])))
            else:
                self.write(codec.set(str(cmd["key"]), cmd["value"]))
        elif c == "set_mode":
            mode = cmd["mode"]
            if mode not in ("manual", "auto"):
                raise ValueError(f"bad mode {mode!r}")
            self.state["mode"] = mode
            self.log.info("mode -> %s", mode)
        elif c == "set_location":
            gp = GeoPoint(lat=cmd["lat"], lon=cmd["lon"], alt_m=cmd.get("alt_m", 0.0))
            self.state["location"] = gp.model_dump()
            self._pad_angles()
        else:
            super().handle_command(cmd)
            return
        self._publish_state()


def _wrap180(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


# ----------------------------------------------------------------------- auto-aim
def look_angles(target: dict[str, float], site: dict[str, float]) -> tuple[float, float, float]:
    """Azimuth (deg, from true north), elevation (deg), slant range (m) from site to target."""
    az, el, rng = pymap3d.geodetic2aer(
        target["lat"], target["lon"], target["alt_m"], site["lat"], site["lon"], site["alt_m"])
    return float(az), float(el), float(rng)


class AutoAimOptions(BaseModel):
    #: Tracker plugin names to drive.
    trackers: list[str]
    #: Position topics, in priority order (wildcards allowed).
    sources: list[str] = ["position.*"]
    rate_hz: float = 5.0
    #: Don't resend if the command changed by less than this (deg).
    min_change_deg: float = 0.2
    #: Ignore fixes older than this.
    max_age_s: float = 5.0
    #: Linear extrapolation using reported vertical velocity to compensate latency.
    lead_s: float = 0.0
    #: Ignore ``position.*.gs`` (ground station's own GPS) topics.
    ignore_gs: bool = True


@register_plugin("autoaim")
class AutoAim(Plugin):
    """Points trackers in auto mode at the freshest rocket GPS fix."""

    Options = AutoAimOptions
    publishes = ("autoaim.<name>",)

    def on_start(self) -> None:
        self.fixes: dict[str, Message] = {}
        self.trackers: dict[str, dict[str, Any]] = {}
        self.last_sent: dict[str, tuple[float, float]] = {}
        self.vehicle_warnings = self.check_vehicles()
        for w in self.vehicle_warnings:
            self.log.warning(w)
        self.subscribe(*self.opts.sources, handler=self._on_pos, maxsize=1000)
        self.subscribe(*(f"tracker.{t}" for t in self.opts.trackers), handler=self._on_trk,
                       maxsize=1000)
        self.set_state(State.WAITING, "no position yet")

    def check_vehicles(self) -> list[str]:
        """Warn when a tracker would be aimed using the *other* stage's positions.

        Mixing them is the classic two-stage mistake: after separation the
        booster's GPS would drag the sustainer tracker away from the sustainer.
        """
        app = self.ctx.app
        if app is None:
            return []
        from fnmatch import fnmatchcase

        flying = {"sustainer", "booster"}
        warnings = []
        for t in self.opts.trackers:
            trk = app.plugins.get(t)
            if trk is None:
                warnings.append(f"tracker {t!r} is not configured")
                continue
            tv = trk.vehicle
            if self.vehicle in flying and tv in flying and tv != self.vehicle:
                warnings.append(f"{self.name} is for the {self.vehicle} but drives tracker "
                                f"{t!r} assigned to the {tv}")
            for name, p in app.plugins.items():
                if p.publishes_positions and p.vehicle in flying and tv in flying \
                        and p.vehicle != tv and any(
                        fnmatchcase(f"position.{name}", pat) for pat in self.opts.sources):
                    warnings.append(f"tracker {t!r} ({tv}) would follow position.{name} "
                                    f"from the {p.vehicle}")
        return warnings

    def _on_pos(self, msgs: list[Message]) -> None:
        for m in msgs:
            if self.opts.ignore_gs and m.topic.endswith(".gs"):
                continue
            self.fixes[m.topic] = m

    def _on_trk(self, msgs: list[Message]) -> None:
        for m in msgs:
            self.trackers[m.topic.split(".", 1)[1]] = m.data

    def best_fix(self) -> Message | None:
        """Freshest fix, preferring earlier entries in ``sources`` on ties within 1 s."""
        now = time.time()
        fresh = [m for m in self.fixes.values() if now - m.t_wall <= self.opts.max_age_s]
        if not fresh:
            return None
        newest = max(m.t_wall for m in fresh)
        from fnmatch import fnmatchcase

        def prio(m: Message) -> int:
            for i, pat in enumerate(self.opts.sources):
                if fnmatchcase(m.topic, pat):
                    return i
            return len(self.opts.sources)

        candidates = [m for m in fresh if newest - m.t_wall <= 1.0]
        return min(candidates, key=lambda m: (prio(m), -m.t_wall))

    def run(self) -> None:
        period = 1.0 / self.opts.rate_hz
        while not self.sleep(period):
            fix = self.best_fix()
            if fix is None:
                self.set_state(State.WAITING, "no fresh position")
                continue
            target = dict(fix.data)
            if self.opts.lead_s:
                age = time.time() - fix.t_wall
                target["alt_m"] += target.get("vvel_mps", 0.0) * (age + self.opts.lead_s)
            solutions = {}
            for name in self.opts.trackers:
                trk = self.trackers.get(name)
                if not trk or not trk.get("location"):
                    continue
                az, el, rng = look_angles(target, trk["location"])
                solutions[name] = {"az": az, "el": el, "range_m": rng}
                if trk.get("mode") != "auto" or trk.get("device_state") == "disabled" \
                        or trk.get("target") is None:
                    # It ignores points now, or has not taken one yet: send the next one
                    # however little the rocket moved (one sitting on the pad never moves).
                    self.last_sent.pop(name, None)
                    if trk.get("mode") != "auto":
                        continue
                prev = self.last_sent.get(name)
                if prev and abs((az - prev[0] + 180) % 360 - 180) < self.opts.min_change_deg \
                        and abs(el - prev[1]) < self.opts.min_change_deg:
                    continue
                self.bus.publish(f"cmd.{name}", {"cmd": "point", "az": az, "el": el, "auto": True},
                                 source=self.name)
                self.last_sent[name] = (az, el)
                self.count("points")
            self.publish("autoaim", {"source": fix.topic, "target": target,
                                     "solutions": solutions})
            self.mark_data()
            warn = "  ⚠ VEHICLE MISMATCH (see log)" if self.vehicle_warnings else ""
            self.set_state(State.OK, f"following {fix.topic}{warn}")
