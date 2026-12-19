"""Devices panel: which serial device feeds each input, picked from what is plugged in.

Each serial input (Featherweight, WINTER receiver, TeleBT…) gets a menu of the ports on
this machine, described by product, manufacturer, serial number, VID:PID and USB socket.
Choosing one switches the input over at once. *Presets* remember a whole assignment by
device identity, not path, so a preset still finds the right radio after a replug, a
reboot or on another computer's COM numbering. *Write to config* puts the chosen ports in
the YAML file the station was started from, so the next start uses them too.
"""

from __future__ import annotations

import json
import time
from typing import Any

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ...core import ports as P
from ...sources.serial_base import NO_PORT, no_port
from .options import Opt
from .panels import STATE_COLORS, VEHICLE_COLORS, Panel

PRESETS_KEY = "devices/presets"
AUTOLOAD_KEY = "devices/autoload"


class DevicesPanel(Panel):
    """Serial inputs and the devices plugged in: assign, save presets, write to config."""

    title = "Devices"
    IN_COLS = ["Input", "Vehicle", "Type", "Device", "State"]
    DEV_COLS = ["Port", "Product / description", "Manufacturer", "Serial no.", "VID:PID", "USB location",
                "Interface", "Used by"]

    def __init__(self, api: Any):
        super().__init__(api)
        self.settings: QSettings | None = None
        self.ports: list[dict[str, Any]] = []
        self._ports_key = ""
        self._last_scan = 0.0
        self._dev_sized = -1
        self._last_state = 0.0
        self.combos: dict[str, QComboBox] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Preset"))
        self.preset = QComboBox()
        self.preset.setMinimumWidth(160)
        self.preset.setToolTip("Saved assignments of devices to inputs (matched by serial number, "
                               "so they survive replugging)")
        self.preset.currentTextChanged.connect(self._sync_autoload)
        bar.addWidget(self.preset)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.clicked.connect(lambda: self.apply_preset(self.preset.currentText()))
        save = QPushButton("Save as…")
        save.setToolTip("Remember the current assignment as a preset")
        save.clicked.connect(self._save_preset_dialog)
        self.del_btn = QPushButton("Delete")
        self.del_btn.clicked.connect(self._delete_preset)
        self.autoload = QCheckBox("Apply at startup")
        self.autoload.setToolTip("Apply this preset every time the ground station starts")
        self.autoload.toggled.connect(self._set_autoload)
        for w in (self.apply_btn, save, self.del_btn, self.autoload):
            bar.addWidget(w)
        bar.addStretch()
        self.write_btn = QPushButton("Write to config")
        self.write_btn.clicked.connect(self._write_config)
        rescan = QPushButton("Rescan")
        rescan.clicked.connect(lambda: self.rescan(force=True, user=True))
        bar.addWidget(self.write_btn)
        bar.addWidget(rescan)
        lay.addLayout(bar)

        self.inputs = QTableWidget(0, len(self.IN_COLS))
        self.inputs.setHorizontalHeaderLabels(self.IN_COLS)
        self.inputs.verticalHeader().setVisible(False)
        # Fixed-content columns fit their text; the port column keeps the combo's width and the
        # status column takes the rest. (A stretched port column was squeezed to nothing when a
        # long status message widened its own column.) Too narrow = a scroll bar, never collapse.
        hh = self.inputs.horizontalHeader()
        hh.setMinimumSectionSize(48)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        self.inputs.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.inputs.setWordWrap(False)
        self.inputs.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        lay.addWidget(self.inputs, 1)

        self.found = QLabel()
        self.found.setStyleSheet("font-weight:700;margin-top:6px")
        lay.addWidget(self.found)
        self.devices = QTableWidget(0, len(self.DEV_COLS))
        self.devices.setHorizontalHeaderLabels(self.DEV_COLS)
        self.devices.verticalHeader().setVisible(False)
        dh = self.devices.horizontalHeader()
        dh.setMinimumSectionSize(48)
        dh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)  # sized after each fill; draggable
        dh.setStretchLastSection(True)
        self.devices.setWordWrap(False)
        self.devices.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.devices.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        lay.addWidget(self.devices, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.write_btn.setEnabled(bool(api.config_path))
        self.write_btn.setToolTip(f"Write the chosen ports into {api.config_path}" if api.config_path
                                  else "The station was not started from a config file")
        self._build_inputs()
        self.rescan(force=True)
        self.apply_options()

    def options(self) -> list[Opt]:
        return [Opt("scan_s", "Look for new devices every (s)", 2.0, minimum=0.5, maximum=30),
                Opt("hide_other", "Hide devices without USB info (Bluetooth, debug console)", True)]

    def apply_options(self) -> None:
        self._ports_key = ""  # redraw the device list with the new filter
        self.rescan(force=True)

    # ------------------------------------------------------------- settings
    def attach_settings(self, settings: QSettings) -> None:
        """Called once by the main window: load presets, apply the startup preset."""
        self.settings = settings
        self._refresh_presets()
        auto = self.settings.value(AUTOLOAD_KEY) or ""
        if auto and auto in self.presets():
            self.preset.setCurrentText(auto)
            self.apply_preset(auto)

    def presets(self) -> dict[str, dict[str, Any]]:
        if self.settings is None:
            return {}
        try:
            data = json.loads(self.settings.value(PRESETS_KEY) or "{}")
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _store(self, presets: dict[str, dict[str, Any]]) -> None:
        if self.settings is not None:
            self.settings.setValue(PRESETS_KEY, json.dumps(presets))
            self.settings.sync()

    def _refresh_presets(self, select: str | None = None) -> None:
        names = sorted(self.presets())
        cur = select or self.preset.currentText()
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems(names)
        if cur in names:
            self.preset.setCurrentText(cur)
        self.preset.blockSignals(False)
        for w in (self.apply_btn, self.del_btn, self.autoload):
            w.setEnabled(bool(names))
        self._sync_autoload()

    def _sync_autoload(self, *_: Any) -> None:
        auto = (self.settings.value(AUTOLOAD_KEY) if self.settings else "") or ""
        self.autoload.blockSignals(True)
        self.autoload.setChecked(bool(auto) and auto == self.preset.currentText())
        self.autoload.blockSignals(False)

    def _set_autoload(self, on: bool) -> None:
        if self.settings is None:
            return
        if on and self.preset.currentText():
            self.settings.setValue(AUTOLOAD_KEY, self.preset.currentText())
        else:
            self.settings.remove(AUTOLOAD_KEY)

    # -------------------------------------------------------------- presets
    def current_assignment(self) -> dict[str, Any]:
        """What a preset stores: per input, the device identity (or the URL as written)."""
        out: dict[str, Any] = {}
        for inp in self.api.serial_inputs():
            p = P.find(inp["port"], self.ports)
            out[inp["name"]] = P.identity(p, self.ports) if p else inp["port"]
        return out

    def save_preset(self, name: str) -> None:
        presets = self.presets()
        presets[name] = self.current_assignment()
        self._store(presets)
        self._refresh_presets(select=name)
        self._say(f"Saved preset '{name}'.")

    def _save_preset_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "Save device preset", "Preset name:",
                                        text=self.preset.currentText() or "Launch day")
        if ok and name.strip():
            self.save_preset(name.strip())

    def _delete_preset(self) -> None:
        name = self.preset.currentText()
        presets = self.presets()
        if name in presets:
            del presets[name]
            self._store(presets)
            if self.settings is not None and self.settings.value(AUTOLOAD_KEY) == name:
                self.settings.remove(AUTOLOAD_KEY)
            self._refresh_presets()
            self._say(f"Deleted preset '{name}'.")

    def apply_preset(self, name: str) -> list[str]:
        """Point every input of the preset at its device; returns the problems."""
        preset = self.presets().get(name)
        if preset is None:
            return [f"no preset '{name}'"]
        self.rescan(force=True)
        known = {i["name"]: i for i in self.api.serial_inputs()}
        problems, changed = [], 0
        for inp, entry in preset.items():
            if inp not in known:
                continue  # an input this config does not have
            port, how = P.resolve(entry, self.ports)
            if port is None:
                what = entry.get("product") or entry.get("description") or entry.get("device") \
                    if isinstance(entry, dict) else entry
                problems.append(f"{inp}: {what} — {how}")
                continue
            if port != known[inp]["port"]:
                self.api.set_port(inp, port)
                changed += 1
        self._say(f"Preset '{name}': {changed} input(s) switched."
                  + ("  Not found: " + "; ".join(problems) if problems else ""), bad=bool(problems))
        self._ports_key = ""
        return problems

    # ---------------------------------------------------------- config file
    def _write_config(self) -> None:
        path = self.api.config_path
        if not path:
            return
        inputs = self.api.serial_inputs()
        text = "\n".join(f"{i['name']}: {i['port']}" for i in inputs)
        if QMessageBox.question(self, "Write ports to config",
                                f"Set these ports in {path}?\n\n{text}") != QMessageBox.StandardButton.Yes:
            return
        failed = [i["name"] for i in inputs if not self.api.save_port(i["name"], i["port"])]
        self._say(f"Wrote ports to {path}." + (f"  Could not find a port: line for {', '.join(failed)}"
                                               if failed else ""), bad=bool(failed))

    # -------------------------------------------------------------- display
    def _say(self, text: str, bad: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{'#e57373' if bad else '#9e9e9e'}")

    def _build_inputs(self) -> None:
        rows = self.api.serial_inputs()
        order = {"sustainer": 0, "booster": 1, "ground": 2}
        rows.sort(key=lambda r: (order.get(r["vehicle"] or "", 3), r["name"]))
        self.inputs.setRowCount(len(rows))
        self.combos.clear()
        for r, inp in enumerate(rows):
            veh = inp["vehicle"] or ""
            for c, text in enumerate([inp["name"], veh.upper(), inp["type"]]):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if c == 1 and VEHICLE_COLORS.get(veh):
                    it.setForeground(QColor(VEHICLE_COLORS[veh]))
                self.inputs.setItem(r, c, it)
            combo = QComboBox()
            combo.setEditable(True)  # sim://, hwgrep://, socket:// … can be typed
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(28)
            combo.activated.connect(lambda _i, n=inp["name"], cb=combo: self._chosen(n, cb))
            combo.lineEdit().returnPressed.connect(lambda n=inp["name"], cb=combo: self._chosen(n, cb))
            self.combos[inp["name"]] = combo
            self.inputs.setCellWidget(r, 3, combo)
            self.inputs.setColumnWidth(3, max(self.inputs.columnWidth(3), combo.sizeHint().width() + 8))
            st = QTableWidgetItem()
            st.setFlags(st.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.inputs.setItem(r, 4, st)
        if not rows:
            self._say("No serial inputs in this configuration.")

    def _chosen(self, name: str, combo: QComboBox) -> None:
        typed = combo.lineEdit().isModified()
        port = (combo.currentText().strip() if typed else None) or combo.currentData() \
            or combo.currentText().strip()
        combo.lineEdit().setModified(False)  # chosen: the next scan may refill this list
        combo.lineEdit().clearFocus()
        if port:
            self.api.set_port(name, port)
            what = "no port (disconnected)" if no_port(port) else port
            self._say(f"{name} → {what} (until restart; save a preset or write to config to keep it)")
            self._ports_key = ""

    def _fill_combo(self, combo: QComboBox, current: str, used: dict[str, list[str]], me: str,
                    user: bool = False) -> bool:
        """Refill one input's list. False = left alone because the operator is choosing.

        Only an open list, or text being typed, holds it (not mere focus: after a choice the
        box keeps focus, and that froze the list, so a newly plugged device never showed up).
        Rescan pressed by the operator refills even half-typed text.
        """
        if combo.view().isVisible() or (combo.lineEdit().isModified() and not user):
            return False
        combo.blockSignals(True)
        combo.clear()
        here = None if no_port(current) else P.find(current, self.ports)
        combo.addItem(NONE_LABEL, NO_PORT)
        combo.setItemData(0, "Hold no device: close the port and stop retrying", Qt.ItemDataRole.ToolTipRole)
        for p in self.ports:
            others = [u for u in used.get(p["device"], []) if u != me]
            label = P.summary(p) + (f"   [used by {', '.join(others)}]" if others else "")
            combo.addItem(label, p["device"])
            combo.setItemData(combo.count() - 1, _details(p), Qt.ItemDataRole.ToolTipRole)
        if here is not None:
            combo.setCurrentIndex(combo.findData(here["device"]))
        elif no_port(current):
            combo.setCurrentIndex(0)
        else:
            missing = "" if "://" in current else "   (not plugged in)"
            combo.insertItem(1, current + missing, current)
            combo.setCurrentIndex(1)
        combo.setToolTip(_details(here) if here else current)
        combo.lineEdit().setModified(False)
        combo.blockSignals(False)
        return True

    def rescan(self, force: bool = False, user: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_scan < self.opts["scan_s"]:
            return
        self._last_scan = now
        try:
            ports = self.api.serial_ports()
        except Exception as e:  # noqa: BLE001 - a flaky OS query must not break the UI
            self._say(f"Could not list serial ports: {e}", bad=True)
            return
        if self.opts["hide_other"]:
            ports = [p for p in ports if P.is_usb(p) or "usb" in p["device"].lower()
                     or p["device"].upper().startswith("COM")]
        inputs = self.api.serial_inputs()
        key = json.dumps([ports, inputs], sort_keys=True, default=str)
        if key == self._ports_key and not user:
            return
        self._ports_key = key
        self.ports = ports
        used: dict[str, list[str]] = {}
        for i in inputs:
            p = P.find(i["port"], ports)
            if p:
                used.setdefault(p["device"], []).append(i["name"])
        skipped = False
        for i in inputs:
            if i["name"] in self.combos:
                skipped |= not self._fill_combo(self.combos[i["name"]], i["port"], used, i["name"], user)
        if skipped:
            self._ports_key = ""  # try that list again next scan, or it stays stale
        self.found.setText(f"Devices plugged in ({len(ports)})" if ports else
                           "No USB serial devices found: plug them in (and check cables carry data)")
        self.devices.setRowCount(len(ports))
        for r, p in enumerate(ports):
            cells = [p["device"], p.get("product") or p.get("description") or "", p.get("manufacturer") or "",
                     p.get("serial_number") or "", P.vid_pid(p), p.get("location") or "",
                     p.get("interface") or "", ", ".join(used.get(p["device"], []))]
            for c, text in enumerate(cells):
                it = self.devices.item(r, c)
                if it is None:
                    it = QTableWidgetItem()
                    self.devices.setItem(r, c, it)
                it.setText(text)
                it.setToolTip(_details(p))
        if ports and (self._dev_sized != len(ports)):  # fit once per change in the list, then the
            self._dev_sized = len(ports)                # operator's drags stay (capped: long names elide)
            self.devices.resizeColumnsToContents()
            for c in range(self.devices.columnCount()):
                self.devices.setColumnWidth(c, min(self.devices.columnWidth(c), 260))

    def tick(self, visible: bool) -> None:
        if not visible:
            return
        self.rescan()
        now = time.monotonic()
        if now - self._last_state < 0.5:
            return
        self._last_state = now
        snap = self.api.snapshot()
        for r in range(self.inputs.rowCount()):
            name = self.inputs.item(r, 0).text()
            s = snap.get(name)
            it = self.inputs.item(r, 4)
            if s is None or it is None:
                continue
            it.setText(f"{s['state'].upper()}  {s['detail']}")
            it.setToolTip(it.text())
            it.setBackground(QColor(STATE_COLORS.get(s["state"], "#555")))


NONE_LABEL = "(none: no port)"


def _details(p: dict[str, Any] | None) -> str:
    if not p:
        return ""
    rows = [("Port", p["device"]), ("Product", p.get("product")), ("Description", p.get("description")),
            ("Manufacturer", p.get("manufacturer")), ("Serial number", p.get("serial_number")),
            ("VID:PID", P.vid_pid(p)), ("USB location", p.get("location")), ("Interface", p.get("interface")),
            ("Hardware ID", p.get("hwid"))]
    return "\n".join(f"{k}: {v}" for k, v in rows if v)
