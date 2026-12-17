"""Go/No-Go poll: the launch director polls every station before the count.

Each station (Range safety, Tracking, Recovery, ...) answers GO, NO-GO or
HOLD. During a poll the stations are called in order ("Tracking?"); the
operator clicks the answer in the Go/No-Go panel; the next station is called.
When all are GO: "All stations go. We are go for launch." Any NO-GO stops the
poll and says so.

A station can name plugins it depends on (``requires``); if one of them is not
healthy the panel shows a warning next to that station, but the human answer
is what counts.

Publishes ``poll.<name>`` (the board) on every change and ``event.poll``
(``{"kind": "call"|"answer"|"result"|"cancel", "station", "status", "say"}``)
for the announcer (spoken + captioned) and the livestream poll board.

Commands: ``start``, ``set`` (station, status: go|nogo|hold|pending), ``cancel``,
``reset``.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel

from ..core.messages import Message
from ..core.plugin import Plugin, State, register_plugin

Status = Literal["pending", "go", "nogo", "hold"]


class PollStation(BaseModel):
    name: str
    #: Spoken / shown name (default: the name).
    label: str = ""
    #: Plugins this station depends on; one not OK shows a warning on the board.
    requires: list[str] = []


DEFAULT_STATIONS = [
    PollStation(name="range", label="Range safety"),
    PollStation(name="booster", label="Booster avionics"),
    PollStation(name="sustainer", label="Sustainer avionics"),
    PollStation(name="tracking", label="Tracking"),
    PollStation(name="recovery", label="Recovery"),
    PollStation(name="stream", label="Stream"),
]


class GoNoGoOptions(BaseModel):
    stations: list[PollStation] = DEFAULT_STATIONS
    #: Opening line of a poll.
    opener: str = "Go, no-go poll for launch."
    go_line: str = "All stations go. We are go for launch."
    #: How long the result stays on the broadcast board (s).
    show_result_s: float = 15.0


@register_plugin("gonogo")
class GoNoGo(Plugin):
    """Go/No-Go poll board; drives the announcer and the broadcast poll graphic."""

    Options = GoNoGoOptions
    publishes = ("poll.<name>", "event.poll")

    def on_start(self) -> None:
        self.answers: dict[str, str] = {s.name: "pending" for s in self.opts.stations}
        self.active = False
        self.current: str | None = None
        self.result: str | None = None  # "go" | "nogo" | None
        self.result_t: float | None = None
        self.health: dict[str, str] = {}  # plugin -> state
        self.subscribe("status.*", handler=self._on_status, maxsize=5000)
        self.accept_commands()
        self.set_state(State.OK, f"{len(self.opts.stations)} stations")
        self._publish()

    # -------------------------------------------------------------- queries
    def label(self, name: str) -> str:
        st = next((s for s in self.opts.stations if s.name == name), None)
        return (st.label or st.name) if st else name

    def warnings(self) -> dict[str, list[str]]:
        """Station -> required plugins that are not healthy."""
        out: dict[str, list[str]] = {}
        for s in self.opts.stations:
            bad = [p for p in s.requires if self.health.get(p, "missing") != "ok"]
            if bad:
                out[s.name] = bad
        return out

    def board(self) -> dict[str, Any]:
        warn = self.warnings()
        return {"active": self.active, "current": self.current, "result": self.result,
                "result_t": self.result_t, "show_result_s": self.opts.show_result_s,
                "stations": [{"name": s.name, "label": s.label or s.name, "status": self.answers[s.name],
                              "warn": warn.get(s.name, [])} for s in self.opts.stations]}

    # ------------------------------------------------------------- commands
    def handle_command(self, cmd: dict[str, Any]) -> None:
        c = cmd.get("cmd")
        if c == "start":
            self.start_poll()
        elif c == "set":
            self.answer(str(cmd.get("station")), str(cmd.get("status")))
        elif c == "cancel":
            if self.active:
                self.active, self.current = False, None
                self._event("cancel", say="Poll cancelled.")
                self._publish()
        elif c == "reset":
            self.answers = {k: "pending" for k in self.answers}
            self.active, self.current, self.result, self.result_t = False, None, None, None
            self._publish()
        else:
            raise ValueError(f"unknown command {c!r}")

    def start_poll(self) -> None:
        self.answers = {k: "pending" for k in self.answers}
        self.active, self.result, self.result_t = True, None, None
        self.current = None
        self._event("start", say=self.opts.opener)
        self._advance()

    def answer(self, station: str, status: str) -> None:
        if station not in self.answers:
            raise ValueError(f"unknown station {station!r}")
        if status not in ("pending", "go", "nogo", "hold"):
            raise ValueError(f"status must be go, nogo, hold or pending, not {status!r}")
        self.answers[station] = status
        label = self.label(station)
        if status != "pending":
            word = {"go": "go", "nogo": "no-go", "hold": "holding"}[status]
            self._event("answer", station, status, say=f"{label} is {word}." if self.active else "")
        if self.active:
            if status in ("nogo", "hold"):
                self.active, self.current = False, None
                self.result, self.result_t = "nogo", time.time()
                self._event("result", station, status, say=f"Hold, hold, hold. {label} is "
                            f"{'no-go' if status == 'nogo' else 'holding'}.")
            elif station == self.current or self.current is None:
                self._advance()
        self._publish()

    def _advance(self) -> None:
        nxt = next((s.name for s in self.opts.stations if self.answers[s.name] != "go"), None)
        if nxt is None:
            self.active, self.current = False, None
            self.result, self.result_t = "go", time.time()
            self._event("result", status="go", say=self.opts.go_line)
        else:
            self.current = nxt
            self._event("call", nxt, say=f"{self.label(nxt)}?")
        self._publish()

    # -------------------------------------------------------------- plumbing
    def _on_status(self, msgs: list[Message]) -> None:
        changed = False
        for m in msgs:
            name = m.topic.partition(".")[2]
            if isinstance(m.data, dict) and "state" in m.data:
                if self.health.get(name) != m.data["state"]:
                    self.health[name] = m.data["state"]
                    changed = changed or any(name in s.requires for s in self.opts.stations)
        if changed:
            self._publish()

    def _event(self, kind: str, station: str | None = None, status: str | None = None, say: str = "") -> None:
        self.bus.publish("event.poll", {"kind": kind, "station": station,
                                        "label": self.label(station) if station else None,
                                        "status": status, "say": say, "t_wall": time.time()},
                         source=self.name)

    def _publish(self) -> None:
        self.publish("poll", self.board())
        self.mark_data()
