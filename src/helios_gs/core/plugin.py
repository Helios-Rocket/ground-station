"""Plugin base class and registry: the plug-and-play extension point.

Every data source, output, and service is a :class:`Plugin`. Adding a new one is:

1. Subclass :class:`Plugin` (or a helper base such as
   :class:`~helios_gs.sources.serial_base.SerialSource`).
2. Optionally declare an ``Options`` pydantic model for its config keys.
3. Decorate it with ``@register_plugin("my_type")``.
4. Reference it from the YAML config: ``type: my_type`` (built-ins), or
   ``type: my_package.my_module:MyPlugin`` for code living outside this repo.

See ``docs/PLUGINS.md`` for a worked example.
"""

from __future__ import annotations

import importlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict

from .bus import MessageBus, SubscriptionWorker
from .messages import Message

if TYPE_CHECKING:
    from .app import GroundStation

log = logging.getLogger(__name__)


class State(StrEnum):
    """Lifecycle / health state shown in the UI status panel."""

    STOPPED = "stopped"
    STARTING = "starting"
    OK = "ok"  # running and receiving/sending as expected
    WAITING = "waiting"  # running, but no data yet / device not present
    ERROR = "error"


@dataclass
class PluginStatus:
    """Health snapshot, published on ``status.<name>`` about once a second."""

    name: str
    type: str
    vehicle: str | None = None
    state: State = State.STOPPED
    detail: str = ""
    counters: dict[str, float] = field(default_factory=dict)
    last_data_wall: float | None = None  # time.time() of last useful data

    @property
    def data_age(self) -> float | None:
        return None if self.last_data_wall is None else time.time() - self.last_data_wall


class NoOptions(BaseModel):
    """Default options model: accepts and keeps any keys."""

    model_config = ConfigDict(extra="allow")


@dataclass
class PluginContext:
    """Shared resources handed to every plugin."""

    bus: MessageBus
    session_dir: Path
    station: Any  # StationConfig; typed loosely to avoid an import cycle
    app: GroundStation | None = None


# --------------------------------------------------------------------- registry
_REGISTRY: dict[str, type[Plugin]] = {}


def register_plugin(type_name: str) -> Callable[[type[Plugin]], type[Plugin]]:
    """Class decorator registering a plugin under ``type_name``."""

    def deco(cls: type[Plugin]) -> type[Plugin]:
        if type_name in _REGISTRY and _REGISTRY[type_name] is not cls:
            raise ValueError(f"plugin type {type_name!r} already registered")
        cls.type_name = type_name
        _REGISTRY[type_name] = cls
        return cls

    return deco


def resolve_plugin(type_name: str) -> type[Plugin]:
    """Look up a plugin class by registered name or ``module.path:ClassName``."""
    if ":" in type_name:
        mod_name, cls_name = type_name.split(":", 1)
        cls = getattr(importlib.import_module(mod_name), cls_name)
        if not (isinstance(cls, type) and issubclass(cls, Plugin)):
            raise TypeError(f"{type_name} is not a Plugin subclass")
        return cls
    load_builtin_plugins()
    try:
        return _REGISTRY[type_name]
    except KeyError:
        raise KeyError(
            f"unknown plugin type {type_name!r}; known: {sorted(_REGISTRY)}"
        ) from None


def registered_plugins() -> dict[str, type[Plugin]]:
    load_builtin_plugins()
    return dict(_REGISTRY)


def load_builtin_plugins() -> None:
    """Import built-in plugin modules so their decorators run."""
    from .. import plugins_index  # noqa: F401  (side-effect import)


# ------------------------------------------------------------------- base class
class Plugin:
    """Base class for sources, outputs and services.

    Subclasses usually implement :meth:`run` (called in a dedicated thread,
    must return when :attr:`stopping` is set) and/or subscribe to topics with
    :meth:`subscribe`. Override :meth:`on_start` / :meth:`on_stop` for setup
    and teardown that should happen on the caller's thread.
    """

    type_name: ClassVar[str] = "plugin"
    Options: ClassVar[type[BaseModel]] = NoOptions
    #: Topics this plugin publishes, for documentation and the UI.
    publishes: ClassVar[tuple[str, ...]] = ()
    #: True if this plugin publishes ``position.<name>`` (GPS fixes). Auto-aim
    #: uses it to check that trackers only follow their own stage.
    publishes_positions: ClassVar[bool] = False
    #: Shutdown ordering: lower stops first. Sinks (recorders) use 100 so they
    #: drain everything producers published before stopping.
    stop_order: ClassVar[int] = 0

    def __init__(self, name: str, ctx: PluginContext, options: dict[str, Any] | None = None,
                 vehicle: str | None = None):
        self.name = name
        #: "sustainer", "booster", "ground" or None (from the config's ``vehicle:``).
        self.vehicle = vehicle
        self.ctx = ctx
        self.bus = ctx.bus
        self.opts = self.Options(**(options or {}))
        self.log = logging.getLogger(f"helios.{name}")
        self.status = PluginStatus(name=name, type=self.type_name, vehicle=vehicle)
        self._stop_evt = threading.Event()
        self._threads: list[threading.Thread] = []
        self._workers: list[SubscriptionWorker] = []

    # ----------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self._stop_evt.clear()
        self.set_state(State.STARTING)
        self.on_start()
        if type(self).run is not Plugin.run:
            self.spawn(self._run_guard, name=f"{self.name}-run")
        if self.status.state is State.STARTING:
            self.set_state(State.WAITING)

    def stop(self) -> None:
        self._stop_evt.set()
        for w in self._workers:
            w.stop()
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=3.0)
                if t.is_alive():
                    self.log.warning("thread %s did not stop in time", t.name)
        self._threads.clear()
        self._workers.clear()
        try:
            self.on_stop()
        finally:
            self.set_state(State.STOPPED)

    @property
    def stopping(self) -> bool:
        return self._stop_evt.is_set()

    def sleep(self, seconds: float) -> bool:
        """Interruptible sleep. Returns ``True`` if stop was requested."""
        return self._stop_evt.wait(seconds)

    # ------------------------------------------------------------ override hooks
    def on_start(self) -> None:
        """Called synchronously from :meth:`start`."""

    def on_stop(self) -> None:
        """Called synchronously from :meth:`stop` after threads are joined."""

    def run(self) -> None:
        """Main loop executed in its own thread, if overridden."""

    def handle_command(self, cmd: dict[str, Any]) -> None:
        """Handle a command published on ``cmd.<name>``. Override to accept commands."""
        self.log.warning("%s does not accept commands (got %r)", self.name, cmd)

    # ---------------------------------------------------------------- helpers
    def spawn(self, target: Callable[[], None], name: str) -> threading.Thread:
        t = threading.Thread(target=target, name=name, daemon=True)
        self._threads.append(t)
        t.start()
        return t

    def subscribe(
        self,
        *patterns: str,
        handler: Callable[[list[Message]], None],
        maxsize: int = 50_000,
        idle: Callable[[], None] | None = None,
        idle_period: float = 0.25,
    ) -> SubscriptionWorker:
        """Consume matching topics on a worker thread; ``handler`` gets batches."""
        sub = self.bus.subscribe(*patterns, maxsize=maxsize, name=self.name)
        w = SubscriptionWorker(
            sub, handler, name=f"{self.name}-sub", idle=idle, idle_period=idle_period
        )
        self._workers.append(w)
        w.start()
        return w

    def accept_commands(self) -> None:
        """Route messages on ``cmd.<name>`` to :meth:`handle_command`."""

        def _h(msgs: list[Message]) -> None:
            for m in msgs:
                try:
                    self.handle_command(m.data)
                except Exception as e:  # noqa: BLE001
                    self.log.error("command %r failed: %s", m.data, e)

        self.subscribe(f"cmd.{self.name}", handler=_h, maxsize=1000)

    def publish(self, category: str, data: Any, sub: str | None = None) -> None:
        """Publish on ``<category>.<self.name>[.<sub>]``."""
        topic = f"{category}.{self.name}" + (f".{sub}" if sub else "")
        self.bus.publish(topic, data, source=self.name)

    def set_state(self, state: State, detail: str | None = None) -> None:
        if state is not self.status.state or (detail is not None and detail != self.status.detail):
            self.log.debug("state %s -> %s %s", self.status.state, state, detail or "")
        self.status.state = state
        if detail is not None:
            self.status.detail = detail

    def mark_data(self) -> None:
        """Record that useful data just arrived (drives the 'data age' health check)."""
        self.status.last_data_wall = time.time()

    def count(self, key: str, n: float = 1) -> None:
        c = self.status.counters
        c[key] = c.get(key, 0) + n

    def _run_guard(self) -> None:
        try:
            self.run()
        except Exception as e:
            self.log.exception("run loop crashed")
            self.set_state(State.ERROR, f"crashed: {e}")
