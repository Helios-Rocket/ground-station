"""Go/No-Go panel: run the launch poll (``gonogo`` plugin).

*Start poll* calls the stations in order (the announcer voices it, the stream
shows the board); click each station's answer. A ⚠ next to a station means
a plugin it depends on is not healthy (hover for which).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from .options import Opt
from .panels import Panel

ANSWERS = (("go", "GO", "#2e7d32"), ("nogo", "NO-GO", "#c62828"), ("hold", "HOLD", "#b7950b"))


class PollPanel(Panel):
    """Go/No-Go poll: one row per station with GO / NO-GO / HOLD."""

    title = "Go/No-Go"

    def __init__(self, api: Any):
        super().__init__(api)
        names = api.plugin_names("gonogo")
        self.plugin = names[0] if names else None
        self.sub = api.subscribe("poll.*")
        self.board: dict[str, Any] = {}
        self.rows: dict[str, dict[str, Any]] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        top = QHBoxLayout()
        self.start = QPushButton("Start poll")
        self.start.clicked.connect(lambda: self._send("start"))
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(lambda: self._send("cancel"))
        reset = QPushButton("Reset")
        reset.clicked.connect(lambda: self._send("reset"))
        for b in (self.start, self.cancel, reset):
            b.setEnabled(self.plugin is not None)
            top.addWidget(b)
        top.addStretch()
        self.result = QLabel("" if self.plugin else "No gonogo plugin configured.")
        self.result.setStyleSheet("font-weight:800;letter-spacing:2px")
        top.addWidget(self.result)
        lay.addLayout(top)
        self.grid = QGridLayout()
        self.grid.setColumnStretch(0, 1)
        lay.addLayout(self.grid)
        lay.addStretch()
        self.apply_options()

    def options(self) -> list[Opt]:
        return [Opt("text_pt", "Text size (pt)", 13, minimum=7, maximum=48)]

    def apply_options(self) -> None:
        pt = int(self.opts["text_pt"])
        for r in self.rows.values():
            f = r["label"].font()
            f.setPointSize(pt)
            r["label"].setFont(f)
        f = self.result.font()
        f.setPointSize(pt + 2)
        self.result.setFont(f)

    def _send(self, cmd: str, **kw: Any) -> None:
        if self.plugin:
            self.api.send(self.plugin, cmd, **kw)

    def _build(self, stations: list[dict[str, Any]]) -> None:
        for i, st in enumerate(stations):
            label = QLabel(st["label"])
            warn = QLabel("")
            group = QButtonGroup(self)
            group.setExclusive(True)
            buttons = {}
            for j, (key, text, color) in enumerate(ANSWERS):
                b = QPushButton(text)
                b.setCheckable(True)
                b.setStyleSheet(f"QPushButton:checked {{ background:{color}; color:white; font-weight:700; }}"
                                "QPushButton { padding:4px 12px; }")
                b.clicked.connect(lambda _=False, n=st["name"], k=key: self._send("set", station=n, status=k))
                group.addButton(b)
                buttons[key] = b
                self.grid.addWidget(b, i, 2 + j)
            self.grid.addWidget(label, i, 0)
            self.grid.addWidget(warn, i, 1)
            self.rows[st["name"]] = {"label": label, "warn": warn, "buttons": buttons, "group": group}
        self.apply_options()

    def apply_board(self, b: dict[str, Any]) -> None:
        self.board = b
        if not self.rows:
            self._build(b.get("stations", []))
        for st in b.get("stations", []):
            r = self.rows.get(st["name"])
            if not r:
                continue
            r["group"].setExclusive(False)
            for key, btn in r["buttons"].items():
                btn.setChecked(st["status"] == key)
            r["group"].setExclusive(True)
            cur = st["name"] == b.get("current")
            r["label"].setStyleSheet("font-weight:800; color:#42a5f5" if cur else "")
            r["label"].setText(("▶ " if cur else "") + st["label"])
            r["warn"].setText("⚠" if st.get("warn") else "")
            r["warn"].setToolTip("Not healthy: " + ", ".join(st.get("warn") or []))
        res = b.get("result")
        if b.get("active"):
            self.result.setText("POLLING…")
            self.result.setStyleSheet("font-weight:800;letter-spacing:2px;color:#42a5f5")
        elif res == "go":
            self.result.setText("GO FOR LAUNCH")
            self.result.setStyleSheet("font-weight:800;letter-spacing:2px;color:#2e7d32")
        elif res == "nogo":
            self.result.setText("HOLD")
            self.result.setStyleSheet("font-weight:800;letter-spacing:2px;color:#c62828")
        else:
            self.result.setText("")
        self.cancel.setEnabled(bool(b.get("active")))

    def tick(self, visible: bool) -> None:
        msgs = self.sub.drain()
        if msgs and isinstance(msgs[-1].data, dict):
            self.apply_board(msgs[-1].data)
