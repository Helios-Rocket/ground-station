"""System watch: the laptop's own disk and battery, the two things that end a launch day.

* **Disk**: free space where the session records, the current write rate,
  and so how long recording can go on ("~2 h 10 min left").
* **Battery**: charge and whether it is on AC (macOS ``pmset``, Linux
  ``/sys/class/power_supply``, Windows ``GetSystemPowerStatus``; no extra
  dependencies). Machines without a battery skip this.

The plugin goes WAITING (warning) or ERROR (critical), so the Health tab and
the header's GO/NO-GO show it, and publishes ``event.alert`` (``{"text",
"level"}``) once per new problem, which the announcer speaks. State on
``system.<name>``.
"""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
import time
from collections import deque
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..core.plugin import Plugin, State, register_plugin

GB = 1024**3


def read_battery() -> tuple[float, bool] | None:
    """(percent, on_ac) or None if there is no battery / it can't be read."""
    system = platform.system()
    try:
        if system == "Darwin":
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3).stdout
            m = re.search(r"(\d+)%", out)
            if not m or "InternalBattery" not in out:
                return None
            return float(m.group(1)), "AC Power" in out
        if system == "Linux":
            for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
                pct = float((bat / "capacity").read_text().strip())
                status = (bat / "status").read_text().strip().lower()
                return pct, status != "discharging"
            return None
        if system == "Windows":
            import ctypes

            class _SPS(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

            s = _SPS()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):  # type: ignore[attr-defined]
                return None
            if s.BatteryFlag == 128 or s.BatteryLifePercent == 255:  # no system battery
                return None
            return float(s.BatteryLifePercent), s.ACLineStatus == 1
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def fmt_duration(s: float) -> str:
    if s >= 48 * 3600:
        return f"{s / 86400:.0f} days"
    h, m = divmod(int(s // 60), 60)
    return f"{h} h {m:02d} min" if h else f"{m} min"


class SystemOptions(BaseModel):
    period_s: float = 10.0
    #: Warn / critical below this much free disk (GB) ...
    disk_warn_gb: float = 20.0
    disk_crit_gb: float = 5.0
    #: ... or below this much recording time left at the current write rate (minutes).
    record_warn_min: float = 60.0
    record_crit_min: float = 15.0
    #: Warn / critical on battery power below these charge levels (%).
    battery_warn_pct: float = 40.0
    battery_crit_pct: float = 15.0
    #: Say so when AC power is lost (an alert only: running on battery is not a NO-GO).
    warn_on_battery: bool = True
    battery: bool = True


@register_plugin("system")
class SystemWatch(Plugin):
    """Disk space / recording time left and laptop battery, as health and spoken alerts."""

    Options = SystemOptions
    publishes = ("system.<name>", "event.alert")

    def on_start(self) -> None:
        self.samples: deque[tuple[float, int]] = deque(maxlen=60)  # (t, used bytes)
        self.alerted: set[str] = set()
        self.battery_reader = read_battery
        self.disk_reader = lambda: shutil.disk_usage(self._path())
        self.info: dict[str, Any] = {}
        self.check()

    def _path(self) -> str:
        p = Path(self.ctx.session_dir)
        while not p.exists() and p.parent != p:
            p = p.parent
        return str(p)

    def run(self) -> None:
        while not self.sleep(self.opts.period_s):
            self.check()

    def check(self, now: float | None = None) -> dict[str, Any]:
        o = self.opts
        now = time.time() if now is None else now
        problems: list[tuple[str, str, str]] = []  # (key, level, text)
        info: dict[str, Any] = {}
        try:
            du = self.disk_reader()
        except OSError as e:
            du = None
            problems.append(("disk_err", "crit", f"cannot read disk space: {e}"))
        if du is not None:
            free = du.free
            self.samples.append((now, du.used))
            rate = 0.0
            old = next((s for s in self.samples if now - s[0] >= 20), None)
            if old is not None:
                t0, u0 = self.samples[0]
                rate = max(0.0, (du.used - u0) / max(1e-6, now - t0))
            left = free / rate if rate > 64 * 1024 else None  # ignore idle noise (< 64 KB/s)
            info.update(disk_free_gb=round(free / GB, 1), disk_rate_mbps=round(rate * 8 / 1e6, 1),
                        record_left_s=None if left is None else round(left))
            gb = free / GB
            if gb < o.disk_crit_gb or (left is not None and left < o.record_crit_min * 60):
                problems.append(("disk", "crit", f"disk almost full: {gb:.1f} GB free"
                                 + (f", about {fmt_duration(left)} of recording left" if left else "")))
            elif gb < o.disk_warn_gb or (left is not None and left < o.record_warn_min * 60):
                problems.append(("disk", "warn", f"disk space low: {gb:.1f} GB free"
                                 + (f", about {fmt_duration(left)} of recording left" if left else "")))
        bat = self.battery_reader() if o.battery else None
        if bat is not None:
            pct, ac = bat
            info.update(battery_pct=pct, on_ac=ac)
            if not ac and pct < o.battery_crit_pct:
                problems.append(("battery", "crit", f"battery critical: {pct:.0f}%, plug in now"))
            elif not ac and pct < o.battery_warn_pct:
                problems.append(("battery", "warn", f"battery low: {pct:.0f}%"))
            elif not ac and o.warn_on_battery:
                problems.append(("ac", "info", f"on battery power ({pct:.0f}%)"))
        info["problems"] = [p[2] for p in problems if p[1] != "info"]
        self.info = info
        # alerts: once per (key, level); cleared when the problem goes away
        active = {f"{k}:{lvl}" for k, lvl, _ in problems}
        for k, lvl, text in problems:
            if f"{k}:{lvl}" not in self.alerted:
                self.bus.publish("event.alert", {"text": text[0].upper() + text[1:] + ".",
                                                 "level": lvl, "source": self.name, "t_wall": now},
                                 source=self.name)
        self.alerted = active
        # health
        parts = []
        if "disk_free_gb" in info:
            left = info.get("record_left_s")
            parts.append(f"disk {info['disk_free_gb']:.0f} GB free"
                         + (f" (~{fmt_duration(left)} at {info['disk_rate_mbps']:.0f} Mb/s)" if left else ""))
        if "battery_pct" in info:
            parts.append(f"battery {info['battery_pct']:.0f}%{' on AC' if info['on_ac'] else ''}")
        detail = " · ".join(parts) or "nothing to watch"
        health = [p for p in problems if p[1] != "info"]
        if any(lvl == "crit" for _, lvl, _ in health):
            self.set_state(State.ERROR, "; ".join(p[2] for p in health))
        elif health:
            self.set_state(State.WAITING, "; ".join(p[2] for p in health))
        else:
            self.set_state(State.OK, detail)
        self.publish("system", {**info, "detail": detail})
        self.mark_data()
        return info

