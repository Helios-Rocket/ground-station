"""Example external plugins: copy this file to start your own.

Reference from a config without touching helios_gs at all::

    - name: apogee
      type: examples.my_plugins:ApogeeDetector
      sources: ["telemetry.*"]

    - name: thermo
      type: examples.my_plugins:CsvLineSource
      port: /dev/ttyUSB3
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from helios_gs.core.messages import Message
from helios_gs.core.plugin import Plugin, State
from helios_gs.sources.serial_base import SerialSource


class ApogeeDetector(Plugin):
    """Example *processing* plugin: watches heights, publishes ``event.<name>`` at apogee."""

    class Options(BaseModel):
        sources: list[str] = ["telemetry.*"]
        drop_m: float = 30.0  # declare apogee once we fall this far below the max

    def on_start(self) -> None:
        self.max_h: dict[str, float] = {}
        self.fired: set[str] = set()
        self.subscribe(*self.opts.sources, handler=self.on_messages)
        self.set_state(State.OK, "armed")

    def on_messages(self, msgs: list[Message]) -> None:
        for m in msgs:
            h = m.data.get("height_m")
            if h is None or m.topic in self.fired:
                continue
            peak = self.max_h[m.topic] = max(self.max_h.get(m.topic, h), h)
            if peak - h >= self.opts.drop_m:
                self.fired.add(m.topic)
                self.publish("event", {"event": "apogee", "source": m.topic, "height_m": peak})
                self.log.info("APOGEE %.0f m from %s", peak, m.topic)


class CsvLineSource(SerialSource):
    """Example *source* plugin: a device printing ``name=value,name=value`` lines."""

    def parse_frame(self, frame: bytes) -> None:
        pkt: dict[str, Any] = {"type": "csv"}
        for part in frame.decode("ascii", "replace").split(","):
            k, sep, v = part.partition("=")
            if sep:
                try:
                    pkt[k.strip()] = float(v)
                except ValueError:
                    pkt[k.strip()] = v.strip()
        if len(pkt) > 1:
            self.emit(pkt)
