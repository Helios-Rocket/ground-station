"""Named UI setups: window arrangement + every panel's options, saved and shared.

A setup is a small JSON document::

    {"format": "helios-gs-setup", "version": 1, "name": "Flight",
     "layout_version": 2, "window_state": "<base64 QMainWindow.saveState>",
     "font_pt": 13, "panels": {"TelemetryPanel": {"options": {...}, "graphs": [...]}}}

*My setups* live in the user's QSettings. *Shared setups* are ``*.json`` files
in ``ui_settings.setups_dir`` (default ``config/setups/``): export one from
the Setups menu, commit it, and the whole team gets it in their menu.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings

FORMAT = "helios-gs-setup"
VERSION = 1


class SetupError(ValueError):
    pass


def validate(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise SetupError("not a Helios ground station setup file")
    if int(doc.get("version", 0)) > VERSION:
        raise SetupError(f"setup was saved by a newer version (format {doc.get('version')})")
    if not isinstance(doc.get("panels", {}), dict):
        raise SetupError("setup 'panels' must be a mapping")
    return doc


def new_setup(name: str, window_state: str, layout_version: int, panels: dict[str, Any],
              font_pt: int | None) -> dict[str, Any]:
    return {"format": FORMAT, "version": VERSION, "name": name,
            "saved": datetime.now(UTC).isoformat(timespec="seconds"),
            "layout_version": layout_version, "window_state": window_state,
            "font_pt": font_pt, "panels": panels}


def read_file(path: str | Path) -> dict[str, Any]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SetupError(f"cannot read {path}: {e}") from e
    return validate(doc)


def write_file(path: str | Path, doc: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "setup"


class SetupStore:
    """User setups in QSettings (group ``setups``) plus shared files in a folder."""

    GROUP = "setups"

    def __init__(self, settings: QSettings, shared_dir: str | Path | None):
        self.settings = settings
        self.shared_dir = Path(shared_dir) if shared_dir else None

    # user setups -----------------------------------------------------------
    def names(self) -> list[str]:
        self.settings.beginGroup(self.GROUP)
        try:
            keys = self.settings.childKeys()
        finally:
            self.settings.endGroup()
        out = []
        for k in keys:
            try:
                out.append(json.loads(self.settings.value(f"{self.GROUP}/{k}"))["name"])
            except Exception:  # noqa: BLE001,S112 - skip corrupt entries
                continue
        return sorted(out, key=str.lower)

    def _key(self, name: str) -> str:
        return f"{self.GROUP}/{slug(name)}"

    def exists(self, name: str) -> bool:
        return self.settings.contains(self._key(name))

    def save(self, doc: dict[str, Any]) -> None:
        self.settings.setValue(self._key(doc["name"]), json.dumps(doc))
        self.settings.sync()

    def load(self, name: str) -> dict[str, Any]:
        raw = self.settings.value(self._key(name))
        if not raw:
            raise SetupError(f"no setup named {name!r}")
        return validate(json.loads(raw))

    def delete(self, name: str) -> None:
        self.settings.remove(self._key(name))
        self.settings.sync()

    # shared setups --------------------------------------------------------
    def shared(self) -> dict[str, Path]:
        """Name -> file for every readable setup in the shared folder."""
        if not self.shared_dir or not self.shared_dir.is_dir():
            return {}
        out: dict[str, Path] = {}
        for p in sorted(self.shared_dir.glob("*.json")):
            try:
                out[read_file(p).get("name") or p.stem] = p
            except SetupError:
                continue
        return out

    def find(self, name_or_path: str) -> dict[str, Any]:
        """A user setup, a shared setup by name, or a path to a setup file."""
        if self.exists(name_or_path):
            return self.load(name_or_path)
        shared = self.shared()
        if name_or_path in shared:
            return read_file(shared[name_or_path])
        if Path(name_or_path).is_file():
            return read_file(name_or_path)
        raise SetupError(f"no setup named {name_or_path!r} (looked in your setups, "
                         f"{self.shared_dir}, and as a file path)")
