"""Serial devices: what is plugged in, and which input each one feeds.

A *port preset* maps input plugins to devices. Device paths are not stable (Windows
renumbers COM ports, macOS ``usbmodem`` names follow the USB socket), so a preset
remembers each device's identity too (USB VID:PID, serial number, physical location)
and :func:`resolve` finds the same device again wherever it shows up today.

A preset entry is either a plain string (a URL such as ``sim://…`` or ``hwgrep://…``,
used as it is) or a dict made by :func:`identity`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: Identity fields kept in a preset (besides ``device``).
ID_KEYS = ("vid", "pid", "serial_number", "location", "interface", "description", "manufacturer", "product")


def describe_ports() -> list[dict[str, Any]]:
    """Serial ports on this machine with everything the OS says about them."""
    from serial.tools import list_ports

    out = []
    for p in sorted(list_ports.comports(), key=lambda p: p.device):
        out.append({"device": p.device, "name": p.name, "description": _clean(p.description),
                    "hwid": _clean(p.hwid), "vid": p.vid, "pid": p.pid,
                    "serial_number": p.serial_number, "location": p.location,
                    "manufacturer": p.manufacturer, "product": p.product, "interface": p.interface})
    return out


def _clean(s: str | None) -> str | None:
    return None if s in (None, "", "n/a") else s


def is_usb(p: dict[str, Any]) -> bool:
    return p.get("vid") is not None


def same_path(a: str, b: str) -> bool:
    """``/dev/tty.X`` and ``/dev/cu.X`` are the same macOS device."""
    def norm(s: str) -> str:
        return re.sub(r"^/dev/(tty|cu)\.", "/dev/", s)
    return a == b or norm(a) == norm(b)


def _siblings(p: dict[str, Any], ports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The ports of the same USB device (a dual-serial Teensy has two), in path order."""
    if p.get("vid") is None or not p.get("serial_number"):
        return [p]
    return sorted((q for q in ports if q.get("vid") == p["vid"] and q.get("pid") == p.get("pid")
                   and q.get("serial_number") == p["serial_number"]), key=lambda q: q["device"]) or [p]


def identity(p: dict[str, Any], ports: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """What a preset stores for a port from :func:`describe_ports` (``ports``: all of them,
    so a device with several ports also remembers which one this is)."""
    out = {"device": p["device"], **{k: p.get(k) for k in ID_KEYS if p.get(k) is not None}}
    sib = _siblings(p, ports or [p])
    if len(sib) > 1:
        out["siblings"] = len(sib)
        out["port_index"] = next(i for i, q in enumerate(sib) if q["device"] == p["device"])
    return out


def _if_part(loc: str | None) -> str | None:
    """The interface part of a USB location (``1-1:1.2`` -> ``1.2``): the same in any socket."""
    return loc.rsplit(":", 1)[1] if loc and ":" in loc else None


def vid_pid(p: dict[str, Any]) -> str:
    return f"{p['vid']:04X}:{p['pid']:04X}" if p.get("vid") is not None and p.get("pid") is not None else ""


def summary(p: dict[str, Any]) -> str:
    """One line for a menu: ``cu.usbmodem1101 — Teensy (PJRC) · SN 123 · 16C0:0483``."""
    name = p.get("name") or Path(p["device"]).name
    what = p.get("product") or p.get("description") or ""
    if p.get("manufacturer") and p["manufacturer"] not in what:
        what = f"{what} ({p['manufacturer']})" if what else p["manufacturer"]
    bits = [b for b in (what,
                        f"SN {p['serial_number']}" if p.get("serial_number") else "",
                        p.get("interface") or "",
                        vid_pid(p)) if b]
    return f"{name} — {' · '.join(bits)}" if bits else name


def resolve(entry: str | dict[str, Any], ports: list[dict[str, Any]]) -> tuple[str | None, str]:
    """Today's port for a preset entry: ``(port, how)``; port is ``None`` if it is not plugged in.

    USB devices are matched by VID:PID and serial number; when one device has several
    ports (a dual-serial Teensy) the USB location or interface picks the right one.
    Without a serial number the physical USB location is used, then the path.
    """
    if isinstance(entry, str):
        return entry, "as written"
    dev = entry.get("device")
    if entry.get("vid") is not None:
        same = [p for p in ports if p.get("vid") == entry["vid"] and p.get("pid") == entry.get("pid")]
        if entry.get("serial_number"):
            same = sorted((p for p in same if p.get("serial_number") == entry["serial_number"]),
                          key=lambda p: p["device"])
            how = "serial number"
        else:
            same = [p for p in same if entry.get("location") and p.get("location") == entry["location"]] \
                or [p for p in same if dev and same_path(p["device"], dev)]
            how = "USB socket"
        if not same:
            return None, "not plugged in"
        siblings = int(entry.get("siblings", 1))
        if len(same) == 1 and siblings <= 1:
            return same[0]["device"], how
        # One port of a multi-port device: find which one, without guessing.
        loc, ifc = entry.get("location"), _if_part(entry.get("location"))
        for pick in ([p for p in same if loc and p.get("location") == loc],
                     [p for p in same if entry.get("interface") and p.get("interface") == entry["interface"]],
                     [p for p in same if ifc and _if_part(p.get("location")) == ifc],
                     [p for p in same if dev and same_path(p["device"], dev)]):
            if len(pick) == 1:
                return pick[0]["device"], how
        if len(same) == siblings and "port_index" in entry and entry["port_index"] < len(same):
            return same[entry["port_index"]]["device"], how + " (port order)"
        if len(same) < siblings:
            return None, f"only {len(same)} of the device's {siblings} ports are present"
        return None, "several matching devices"
    for p in ports:
        if dev and same_path(p["device"], dev):
            return p["device"], "path"
    return (dev, "path (not listed)") if dev else (None, "empty")


def find(port: str, ports: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The listed port a configured value refers to (a path, either macOS flavour)."""
    return next((p for p in ports if same_path(p["device"], port)), None)


# ------------------------------------------------------------------ config file
def write_port_to_config(path: str | Path, plugin: str, port: str) -> bool:
    """Set ``port:`` of plugin ``plugin`` in a YAML config, keeping comments and layout.

    Handles the block style used by the shipped configs (``- name: x`` then indented
    keys). Returns False (file untouched) when the plugin or its ``port:`` line is not found.
    """
    return write_key_to_config(path, plugin, "port", port, add=False)


def _yaml_scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    v = str(v)
    return v if re.fullmatch(r"[\w./:\\@+-]+", v) else '"' + v.replace('"', '\\"') + '"'


def write_key_to_config(path: str | Path, plugin: str, key: str, value: Any, add: bool = True) -> bool:
    """Set ``key:`` of plugin ``plugin`` in a YAML config, keeping comments and layout.

    A missing key is added after the plugin's last line (``add``). Returns False (file
    untouched) when the plugin is not found, or the key is missing and ``add`` is off.
    """
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    start = None
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)-\s+name:\s*['\"]?([\w.-]+)['\"]?\s*(#.*)?$", ln)
        if m and m.group(2) == plugin:
            start, indent = i, len(m.group(1))
            break
    if start is None:
        return False
    last, key_indent = start, " " * (indent + 2)
    for j in range(start + 1, len(lines)):
        ln = lines[j]
        if re.match(rf"^\s{{0,{indent}}}-\s", ln) or (ln.strip() and not ln.startswith(" " * (indent + 1))
                                                      and not ln.lstrip().startswith("#")):
            break  # next plugin (or end of the list)
        m = re.match(rf"^(\s*{re.escape(key)}:\s*)(\S.*?)?(\s+#.*)?(\r?\n)?$", ln)
        if m:
            lines[j] = f"{m.group(1)}{_yaml_scalar(value)}{m.group(3) or ''}{m.group(4) or ''}"
            p.write_text("".join(lines), encoding="utf-8")
            return True
        if ln.strip() and not ln.lstrip().startswith("#"):
            last = j
            key_indent = re.match(r"^(\s*)", ln).group(1)
    if not add:
        return False
    if not lines[last].endswith("\n"):
        lines[last] += "\n"
    lines.insert(last + 1, f"{key_indent}{key}: {_yaml_scalar(value)}\n")
    p.write_text("".join(lines), encoding="utf-8")
    return True
