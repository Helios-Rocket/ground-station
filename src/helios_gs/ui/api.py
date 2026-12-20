"""Toolkit-neutral facade between any UI and the ground station.

UIs must only use :class:`StationAPI`, never plugins directly. That keeps
the Qt UI replaceable (web UI, Dear PyGui, TUI...): a new frontend implements
``run(api) -> int`` and registers itself in :data:`UI_BACKENDS`.

Data flow for UIs is *pull-based*: create subscriptions once, then drain them
on a UI timer (e.g. 20 Hz). This batches high-rate data naturally and avoids
cross-thread GUI calls entirely.
"""

from __future__ import annotations

import importlib
import time
from collections.abc import Callable
from typing import Any

from ..core.app import GroundStation
from ..core.bus import Subscription
from ..core.transport import describe_ports


class StationAPI:
    def __init__(self, station: GroundStation):
        self._gs = station

    # ----------------------------------------------------------------- data in
    def subscribe(self, *patterns: str, maxsize: int = 20_000) -> Subscription:
        """Subscribe to bus topics; drain the returned subscription from the UI thread."""
        return self._gs.bus.subscribe(*patterns, maxsize=maxsize, name="ui")

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """Plugin health, keyed by plugin name."""
        return self._gs.snapshot()

    def latest_frame(self, video_name: str) -> Any:
        """Latest frame (numpy BGR) of a video plugin, or ``None``."""
        p = self._gs.plugins.get(video_name)
        return getattr(p, "latest", None)

    def bus_stats(self) -> dict[str, Any]:
        b = self._gs.bus
        return {"published": b.published, "dropped": b.total_dropped(),
                "subscriptions": len(b.subscriptions())}

    # ---------------------------------------------------------------- commands
    def send(self, target: str, command: str, **args: Any) -> None:
        self._gs.send_command(target, command, **args)

    # ------------------------------------------------------------- inventory
    def plugin_names(self, type_name: str | None = None) -> list[str]:
        return [n for n, p in self._gs.plugins.items()
                if type_name is None or p.type_name == type_name]

    def vehicle(self, name: str) -> str | None:
        """``"sustainer"``, ``"booster"``, ``"ground"`` or ``None`` for a plugin (or ``name.sub``)."""
        p = self._gs.plugins.get(name.split(".", 1)[0])
        return p.vehicle if p else None

    def label(self, name: str) -> str:
        """Display name with its vehicle, e.g. ``"SUSTAINER · fw_nose"``."""
        v = self.vehicle(name)
        return f"{v.upper()} · {name}" if v and v != "ground" else name

    def plugin_types(self) -> dict[str, str]:
        return {n: p.type_name for n, p in self._gs.plugins.items()}

    def accepts_raw(self, name: str) -> bool:
        from ..sources.serial_base import SerialSource

        return isinstance(self._gs.plugins.get(name), SerialSource)

    def overlay_url(self) -> str | None:
        for p in self._gs.plugins.values():
            if p.type_name == "overlay":
                return p.url + "/"
        return None

    @property
    def ui_settings(self) -> Any:
        """:class:`~helios_gs.core.config.UiSettings` (tick/plot rates, history length)."""
        return self._gs.config.ui_settings

    @property
    def station_location(self) -> dict[str, float] | None:
        loc = self._gs.config.station.location
        return loc.model_dump() if loc else None

    @property
    def pad_location(self) -> dict[str, float] | None:
        st = self._gs.config.station
        loc = st.pad or st.location
        return loc.model_dump() if loc else None

    @property
    def mission_name(self) -> str:
        return self._gs.config.station.mission_name

    @property
    def logo_path(self) -> str | None:
        logo = self._gs.config.station.logo
        return str(logo) if logo else None

    @property
    def station_name(self) -> str:
        return self._gs.config.station.name

    @property
    def uptime_s(self) -> float | None:
        """Seconds since the station started (and the session recording began)."""
        t = getattr(self._gs, "started_at", None)
        return None if t is None else time.time() - t

    @property
    def session_dir(self) -> str:
        return str(self._gs.session_dir)

    # ------------------------------------------------------------- simulator
    def sim_info(self) -> dict[str, Any] | None:
        """Where the simulated flight is (see :func:`helios_gs.sim.flight.clock_info`),
        or ``None`` when no ``sim://`` device is flying."""
        from ..sim import flight as sim_flight

        return sim_flight.clock_info()

    def sim_control(self, action: str, value: float | None = None) -> None:
        """Drive the simulated flight: ``restart``, ``pause``, ``resume``,
        ``speed`` (value = multiplier) or ``seek`` (value = seconds after liftoff,
        negative = on the pad).

        Going back in time also clears flight events, maxima, milestones and the
        flight report, so the displays show the replayed flight cleanly.
        """
        from ..sim import flight as sim_flight

        if sim_flight.clock_info() is None:
            return
        if action == "restart":
            sim_flight.restart()
        elif action == "pause":
            sim_flight.pause()
        elif action == "resume":
            sim_flight.resume()
        elif action == "speed":
            sim_flight.set_speed(float(value or 1.0))
        elif action == "seek":
            sim_flight.seek_flight(float(value or 0.0))
        else:
            raise ValueError(f"unknown sim action {action!r}")
        self._sync_mission_clock(recycle=action in ("restart", "seek"))
        if action in ("restart", "seek"):
            for n in self.plugin_names("report"):
                self.send(n, "reset")

    def _sync_mission_clock(self, recycle: bool) -> None:
        """Point the mission clock's T-0 at the simulated liftoff."""
        from ..sim import flight as sim_flight

        info = sim_flight.clock_info()
        if info is None:
            return
        t0 = time.time() - info["t_flight"] / info["speed"]
        for n in self.plugin_names("flight_state"):
            if recycle:
                self.send(n, "recycle")
            self.send(n, "set_t0", t=t0)
            if info["paused"] and info["t_flight"] < 0:
                self.send(n, "hold")

    @staticmethod
    def serial_ports() -> list[dict[str, Any]]:
        return describe_ports()

    def serial_inputs(self) -> list[dict[str, Any]]:
        """Every plugin that reads a serial port: name, vehicle, type and the port it uses now."""
        from ..sources.serial_base import SerialSource

        return [{"name": n, "vehicle": p.vehicle, "type": p.type_name, "port": p.opts.port}
                for n, p in self._gs.plugins.items() if isinstance(p, SerialSource)]

    def set_port(self, name: str, port: str) -> None:
        """Point serial input ``name`` at ``port`` now (until restart; see :meth:`save_port`)."""
        self.send(name, "set_port", port=port)

    @property
    def config_path(self) -> str | None:
        """The YAML file the station was started from (``None`` in tests/embedding)."""
        return getattr(self._gs, "config_path", None)

    def save_port(self, name: str, port: str) -> bool:
        """Write ``port`` for plugin ``name`` into the config file (comments are kept)."""
        from ..core.ports import write_port_to_config

        path = self.config_path
        return bool(path) and write_port_to_config(path, name, port)

    def save_option(self, name: str, key: str, value: Any) -> bool:
        """Write ``key: value`` for plugin ``name`` into the config file (added if missing)."""
        from ..core.ports import write_key_to_config

        path = self.config_path
        return bool(path) and write_key_to_config(path, name, key, value)


#: name -> "module:function" taking a StationAPI and returning an exit code.
UI_BACKENDS: dict[str, str] = {
    "qt": "helios_gs.ui.qt.main_window:run",
    "headless": "helios_gs.ui.headless:run",
}


def load_ui(name: str) -> Callable[[StationAPI], int]:
    spec = UI_BACKENDS.get(name, name)  # allow "my.module:run" directly
    mod, _, fn = spec.partition(":")
    return getattr(importlib.import_module(mod), fn)
