"""Declarative panel options and the auto-generated options dialog.

A panel lists its settings as :class:`Opt` objects. The dialog, defaults,
config overrides (``ui_settings.panels`` in YAML) and saved setups all come
from that one list, so adding a setting is one line plus using
``self.opts[key]`` in the panel's ``apply_options``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


@dataclass
class Opt:
    """One user-adjustable setting.

    ``kind`` is inferred from ``default`` unless given: bool, int, float, str,
    ``"choice"`` (one of ``choices``) or ``"set"`` (any subset of ``choices``,
    stored as a sorted list). ``choices`` may be a callable so it can list
    things only known at runtime, such as plugin names.
    """

    key: str
    label: str
    default: Any
    kind: str = ""
    choices: Sequence[Any] | Callable[[], Sequence[Any]] = ()
    minimum: float | None = None
    maximum: float | None = None
    tip: str = ""

    def __post_init__(self) -> None:
        if not self.kind:
            self.kind = {bool: "bool", int: "int", float: "float", str: "str"}.get(
                type(self.default), "str")

    def options(self) -> list[Any]:
        return list(self.choices() if callable(self.choices) else self.choices)

    def coerce(self, v: Any) -> Any:
        """Validate ``v`` (e.g. from YAML or an old saved setup); raises ValueError."""
        if self.kind == "bool":
            if not isinstance(v, bool):
                raise ValueError(f"{self.key}: expected true/false, got {v!r}")
            return v
        if self.kind in ("int", "float"):
            if isinstance(v, bool) or not isinstance(v, int | float):
                raise ValueError(f"{self.key}: expected a number, got {v!r}")
            v = int(v) if self.kind == "int" else float(v)
            if self.minimum is not None:
                v = max(v, type(v)(self.minimum))
            if self.maximum is not None:
                v = min(v, type(v)(self.maximum))
            return v
        if self.kind == "choice":
            if v not in self.options():
                raise ValueError(f"{self.key}: {v!r} is not one of {self.options()}")
            return v
        if self.kind == "set":
            if not isinstance(v, list | tuple | set):
                raise ValueError(f"{self.key}: expected a list, got {v!r}")
            return sorted(str(x) for x in v)  # unknown names kept: the plugin may come back
        return str(v)


def resolve_options(opts: Sequence[Opt], *layers: dict[str, Any] | None,
                    errors: list[str] | None = None) -> dict[str, Any]:
    """Defaults, then each layer on top. Unknown keys and bad values are skipped
    (and described in ``errors``) so a stale setup never breaks the UI."""
    by_key = {o.key: o for o in opts}
    out = {o.key: o.default for o in opts}
    for layer in layers:
        for k, v in (layer or {}).items():
            o = by_key.get(k)
            if o is None:
                if errors is not None:
                    errors.append(f"unknown option {k!r}")
                continue
            try:
                out[k] = o.coerce(v)
            except ValueError as e:
                if errors is not None:
                    errors.append(str(e))
    return out


class OptionsDialog(QDialog):
    """Form for a list of :class:`Opt`. ``on_apply(values)`` is called on OK/Apply."""

    def __init__(self, title: str, opts: Sequence[Opt], values: dict[str, Any],
                 on_apply: Callable[[dict[str, Any]], None], parent: QWidget | None = None,
                 defaults: dict[str, Any] | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"{title} options")
        self.opts, self.on_apply = list(opts), on_apply
        self._initial = dict(values)
        self.editors: dict[str, QWidget] = {}
        form = QFormLayout()
        for o in self.opts:
            w = self._editor(o)
            w.setToolTip(o.tip)
            self.editors[o.key] = w
            form.addRow(o.label, w)
        self.set_values(values)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                | QDialogButtonBox.StandardButton.Apply
                                | QDialogButtonBox.StandardButton.Cancel
                                | QDialogButtonBox.StandardButton.RestoreDefaults)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        btns.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        btns.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            lambda: self.set_values(defaults or {o.key: o.default for o in self.opts}))
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(btns)

    @staticmethod
    def _editor(o: Opt) -> QWidget:
        if o.kind == "bool":
            return QCheckBox()
        if o.kind == "int":
            w = QSpinBox()
            w.setRange(int(o.minimum if o.minimum is not None else -10**9),
                       int(o.maximum if o.maximum is not None else 10**9))
            return w
        if o.kind == "float":
            w = QDoubleSpinBox(decimals=2)
            w.setRange(o.minimum if o.minimum is not None else -1e9,
                       o.maximum if o.maximum is not None else 1e9)
            return w
        if o.kind == "choice":
            w = QComboBox()
            for c in o.options():
                w.addItem(str(c), c)
            return w
        if o.kind == "set":
            w = QListWidget()
            for c in o.options():
                it = QListWidgetItem(str(c))
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Unchecked)
                w.addItem(it)
            w.setMaximumHeight(min(160, 24 * max(1, w.count()) + 8))
            return w
        return QLineEdit()

    def set_values(self, values: dict[str, Any]) -> None:
        for o in self.opts:
            w, v = self.editors[o.key], values.get(o.key, o.default)
            if isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QSpinBox | QDoubleSpinBox):
                w.setValue(v)
            elif isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(v)))
            elif isinstance(w, QListWidget):
                chosen = set(v or ())
                for i in range(w.count()):
                    it = w.item(i)
                    it.setCheckState(Qt.CheckState.Checked if it.text() in chosen
                                     else Qt.CheckState.Unchecked)
            elif isinstance(w, QLineEdit):
                w.setText(str(v))

    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for o in self.opts:
            w = self.editors[o.key]
            if isinstance(w, QCheckBox):
                out[o.key] = w.isChecked()
            elif isinstance(w, QSpinBox | QDoubleSpinBox):
                out[o.key] = w.value()
            elif isinstance(w, QComboBox):
                out[o.key] = w.currentData()
            elif isinstance(w, QListWidget):
                listed = {w.item(i).text() for i in range(w.count())}
                # Keep entries for things not present right now (e.g. an unplugged camera).
                absent = set(self._initial.get(o.key) or ()) - listed
                out[o.key] = sorted(absent | {w.item(i).text() for i in range(w.count())
                                              if w.item(i).checkState() == Qt.CheckState.Checked})
            elif isinstance(w, QLineEdit):
                out[o.key] = w.text()
        return out

    def apply(self) -> None:
        self.on_apply(self.values())

    def accept(self) -> None:
        self.apply()
        super().accept()
