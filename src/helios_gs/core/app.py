"""The :class:`GroundStation` orchestrator.

It owns the message bus, creates one recording *session* directory per run,
instantiates plugins from config, starts/stops them, and periodically
publishes health snapshots. UIs talk to the station only through this class
(see :mod:`helios_gs.ui.api`), so the UI toolkit can be swapped freely.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .bus import MessageBus
from .config import AppConfig
from .plugin import Plugin, PluginContext, State, resolve_plugin

log = logging.getLogger(__name__)


class BusLogHandler(logging.Handler):
    """Forwards log records to the ``log`` topic so the UI can show them."""

    def __init__(self, bus: MessageBus, level: int = logging.INFO):
        super().__init__(level)
        self.bus = bus

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bus.publish(
                "log",
                {"level": record.levelname, "name": record.name, "msg": record.getMessage()},
                source="log",
            )
        except Exception:  # noqa: BLE001
            self.handleError(record)


class GroundStation:
    """Builds and runs the configured plugin graph."""

    def __init__(self, config: AppConfig, session_name: str | None = None):
        self.config = config
        #: The YAML file this station was loaded from (set by the CLI; None when embedded).
        self.config_path: str | None = None
        self.bus = MessageBus()
        stamp = session_name or datetime.now().strftime("%Y%m%d-%H%M%S")
        self.session_dir = Path(config.station.recording_dir) / stamp
        self.ctx = PluginContext(
            bus=self.bus, session_dir=self.session_dir, station=config.station, app=self
        )
        self.plugins: dict[str, Plugin] = {}
        # Simulators read this when their port opens (sim:// only; harmless otherwise).
        from ..sim import flight as sim_flight
        from ..sim.devices import set_rate_override

        sim = config.sim
        set_rate_override(sim.rate_hz)
        pad = sim.pad
        sim_flight.configure(preset=sim.flight, time_scale=sim.time_scale, pad_s=sim.pad_s,
                             launch_az_deg=sim.launch_az_deg,
                             lat0=pad.lat if pad else None, lon0=pad.lon if pad else None,
                             alt0=pad.alt_m if pad else None)
        self._status_thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self._log_handler = BusLogHandler(self.bus)
        self.started = False
        self.started_at: float | None = None

        for pc in config.plugins:
            if not pc.enabled:
                continue
            cls = resolve_plugin(pc.type)
            self.plugins[pc.name] = cls(pc.name, self.ctx, pc.options, vehicle=pc.vehicle)

    # ----------------------------------------------------------------- lifecycle
    def start(self) -> None:
        """Create the session directory and start every plugin.

        A plugin that fails to start is marked ERROR and the rest still start:
        on launch day a missing receiver must not take down the whole station.
        """
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._write_manifest()
        logging.getLogger().addHandler(self._log_handler)
        log.info("session directory: %s", self.session_dir)
        # Sinks (high stop_order) start first so they are subscribed before any
        # source publishes its first byte; otherwise the start of a recording is lost.
        for p in sorted(self.plugins.values(), key=lambda p: -p.stop_order):
            try:
                p.start()
            except Exception as e:
                log.exception("plugin %s failed to start", p.name)
                p.set_state(State.ERROR, f"start failed: {e}")
        self._stop_evt.clear()
        self._status_thread = threading.Thread(
            target=self._status_loop, name="status", daemon=True
        )
        self._status_thread.start()
        self.started = True
        self.started_at = time.time()

    def stop(self) -> None:
        """Stop all plugins: producers first, then sinks, so recorders capture the tail."""
        self._stop_evt.set()
        for p in sorted(self.plugins.values(), key=lambda p: p.stop_order):
            try:
                p.stop()
            except Exception:
                log.exception("plugin %s failed to stop", p.name)
        if self._status_thread:
            self._status_thread.join(timeout=2)
        logging.getLogger().removeHandler(self._log_handler)
        self.started = False

    def __enter__(self) -> GroundStation:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def vehicles(self) -> dict[str, str | None]:
        """Plugin name -> vehicle."""
        return {n: p.vehicle for n, p in self.plugins.items()}

    def _write_manifest(self) -> None:
        """Record which plugin/file belongs to which vehicle, for post-flight analysis.

        Secrets (passwords, stream keys) are never written.
        """
        secret = ("password", "key", "token", "secret")
        plugins = []
        for pc in self.config.plugins:
            if not pc.enabled:
                continue
            opts = {k: ("***" if any(s in k.lower() for s in secret) else v)
                    for k, v in pc.options.items()}
            plugins.append({"name": pc.name, "type": pc.type, "vehicle": pc.vehicle,
                            "options": opts})
        manifest = {
            "station": self.config.station.name,
            "started": datetime.now().isoformat(timespec="seconds"),
            "plugins": plugins,
        }
        (self.session_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, default=str), encoding="utf-8")

    # ------------------------------------------------------------------ commands
    def send_command(self, target: str, command: str, **args: Any) -> None:
        """Send ``{"cmd": command, **args}`` to the plugin named ``target``."""
        if target not in self.plugins:
            raise KeyError(f"no plugin named {target!r}")
        self.bus.publish(f"cmd.{target}", {"cmd": command, **args}, source="ui")

    def plugin(self, name: str) -> Plugin:
        return self.plugins[name]

    def plugins_of_type(self, cls: type) -> list[Any]:
        return [p for p in self.plugins.values() if isinstance(p, cls)]

    # -------------------------------------------------------------------- status
    def snapshot(self) -> dict[str, dict[str, Any]]:
        """Return a JSON-friendly health snapshot of all plugins."""
        out = {}
        for p in self.plugins.values():
            st = p.status
            out[p.name] = {
                "name": st.name,
                "type": st.type,
                "vehicle": st.vehicle,
                "state": st.state.value,
                "detail": st.detail,
                # dict(...) copies atomically under the GIL; asdict() would iterate
                # while reader threads insert keys and can raise RuntimeError.
                "counters": dict(st.counters),
                "last_data_wall": st.last_data_wall,
                "data_age": st.data_age,
            }
        return out

    def _status_loop(self) -> None:
        period = self.config.station.status_period
        while not self._stop_evt.wait(period):
            try:
                self._publish_status()
            except Exception:
                log.exception("status publication failed")

    def _publish_status(self) -> None:
        t0 = time.monotonic()
        for name, snap in self.snapshot().items():
            self.bus.publish(f"status.{name}", snap, source="station")
        self.bus.publish(
            "status._bus",
            {
                "published": self.bus.published,
                "dropped": self.bus.total_dropped(),
                "subscriptions": len(self.bus.subscriptions()),
                "status_cost_ms": (time.monotonic() - t0) * 1000,
            },
            source="station",
        )
