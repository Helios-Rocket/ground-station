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

    @staticmethod
    def serial_ports() -> list[dict[str, Any]]:
        return describe_ports()


#: name -> "module:function" taking a StationAPI and returning an exit code.
UI_BACKENDS: dict[str, str] = {
    "qt": "helios_gs.ui.qt.main_window:run",
    "headless": "helios_gs.ui.headless:run",
}


def load_ui(name: str) -> Callable[[StationAPI], int]:
    spec = UI_BACKENDS.get(name, name)  # allow "my.module:run" directly
    mod, _, fn = spec.partition(":")
    return getattr(importlib.import_module(mod), fn)
