"""Milestones: "now higher than Everest", "faster than a rifle bullet".

Audiences have no feel for "62,000 ft" or "380 m/s", but they know an
airliner, Mt. Everest or the SR-71. This service watches the fused vehicle
state (``vehicle.*`` from ``flight_state``) and publishes one
``event.milestone`` message the first time any stage passes each milestone in
a flight::

    {"vehicle": "sustainer", "kind": "alt", "value": 8849.0, "label": "Higher than Mt. Everest",
     "note": "Highest mountain on Earth", "t_plus": 41.2, "t_wall": ...}

The livestream shows them as callouts and on the altitude ladder; the
announcer reads them out. Values are SI (m, m/s) so the display can format
them in either unit system. Everything is configurable: replace the list in
the config, or leave the plugin out entirely.

Commands: ``reset`` (forget what was passed; also automatic when the mission
recycles).
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin


class Milestone(BaseModel):
    kind: Literal["alt", "speed"] = "alt"
    value: float  # m AGL or m/s
    label: str
    note: str = ""
    #: Short name for the altitude ladder (default: the label).
    short: str = ""


_DEFAULTS = (  # kind, value (m or m/s), short name, label, note
    ("alt", 828, "Burj Khalifa", "Higher than the Burj Khalifa", "Tallest building on Earth"),
    ("alt", 4_421, "Mt. Whitney", "Higher than Mt. Whitney", "Highest peak in the lower 48"),
    ("alt", 8_849, "Everest", "Higher than Mt. Everest", "Highest mountain on Earth"),
    ("alt", 10_668, "Airliners", "Airliner cruising altitude", "Where jets fly"),
    ("alt", 18_288, "Concorde", "Concorde cruising altitude", "Supersonic airliner"),
    ("alt", 18_900, "Armstrong limit", "Armstrong limit",
     "Water boils at body temperature: no survival without a pressure suit"),
    ("alt", 21_336, "U-2", "U-2 spy plane altitude", "Edge of where aircraft can fly"),
    ("alt", 25_929, "SR-71 record", "Above the SR-71 altitude record", "Highest sustained jet flight, 1976"),
    ("speed", 250, "Airliner", "Faster than an airliner", "Jet cruising speed"),
    ("speed", 380, "Rifle bullet", "Faster than a rifle bullet", ".22 rifle muzzle velocity"),
    ("speed", 605, "Concorde", "Faster than Concorde", "Concorde top speed, Mach 2.04"),
)
DEFAULT_MILESTONES = [Milestone(kind=k, value=v, short=sh, label=lab, note=n)
                      for k, v, sh, lab, n in _DEFAULTS]


class MilestonesOptions(BaseModel):
    vehicles: list[str] = ["sustainer", "booster"]
    milestones: list[Milestone] = DEFAULT_MILESTONES
    #: Only count speed milestones while climbing (a falling stage is not news).
    speed_on_ascent_only: bool = True


@register_plugin("milestones")
class MilestonesService(Plugin):
    """Publishes ``event.milestone`` when a stage first passes a famous altitude or speed."""

    Options = MilestonesOptions
    publishes = ("event.milestone", "milestones.<name>")

    def on_start(self) -> None:
        self.passed: dict[int, dict[str, Any]] = {}  # milestone index -> event
        self.t_plus: float | None = None
        self.subscribe("vehicle.*", "mission.*", handler=self._on_msgs, maxsize=10_000)
        self.accept_commands()
        self.set_state(State.OK, f"{len(self.opts.milestones)} milestones")

    def handle_command(self, cmd: dict[str, Any]) -> None:
        if cmd.get("cmd") == "reset":
            self.passed.clear()
        else:
            raise ValueError(f"unknown command {cmd.get('cmd')!r}")

    def _on_msgs(self, msgs: list[Message]) -> None:
        for m in msgs:
            cat, _, name = m.topic.partition(".")
            d = m.data
            if cat == "mission":
                self.t_plus = d.get("t_plus")
                if d.get("mode") == "idle" and not d.get("events"):
                    self.passed.clear()
                continue
            if name not in self.opts.vehicles or not isinstance(d, dict):
                continue
            if d.get("phase") in (None, "pad", "landed"):
                continue
            self.check(name, d)

    def check(self, vehicle: str, st: dict[str, Any]) -> list[dict[str, Any]]:
        """Fire every milestone ``st`` has newly passed; returns the new events."""
        new = []
        alt, speed, vvel = st.get("alt_agl"), st.get("speed"), st.get("vvel")
        stale = set(st.get("stale") or ())
        for i, ms in enumerate(self.opts.milestones):
            if i in self.passed:
                continue
            if ms.kind == "alt":
                hit = alt is not None and "alt_agl" not in stale and alt >= ms.value
            else:
                climbing = vvel is None or vvel > 0 or not self.opts.speed_on_ascent_only
                hit = speed is not None and "speed" not in stale and climbing and speed >= ms.value
            if not hit:
                continue
            ev = {"vehicle": vehicle, "kind": ms.kind, "value": ms.value, "label": ms.label,
                  "note": ms.note, "t_plus": self.t_plus, "t_wall": time.time()}
            self.passed[i] = ev
            new.append(ev)
            self.bus.publish("event.milestone", ev, source=self.name)
            self.mark_data()
        if new:
            self.publish("milestones", {"passed": list(self.passed.values())})
        return new
