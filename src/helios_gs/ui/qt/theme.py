"""Colour themes: one set of tokens drives the Qt palette, the stylesheet and custom-painted widgets.

Themes:

* ``dark``: deep graphite/navy "mission control" (default).
* ``light``: for bright rooms and projectors.
* ``sunlight``: maximum contrast, bigger strokes, for a laptop outdoors in the desert.

Widgets that paint themselves (gauges, timeline, header) read colours with
:func:`color` so they follow the theme; switching themes repaints them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    name: str
    bg: str  # window background
    panel: str  # panel / dock background
    raised: str  # buttons, inputs, header chips
    border: str
    text: str
    muted: str  # secondary text
    faint: str  # tertiary text, grid lines
    accent: str
    ok: str = "#4caf50"
    warn: str = "#ffb300"
    bad: str = "#ef5350"
    track: str = "rgba(255,255,255,28)"  # gauge background arc
    plot_bg: str = "#0d1117"
    dark: bool = True
    extra: dict[str, str] = field(default_factory=dict)


THEMES: dict[str, Theme] = {
    "dark": Theme("dark", bg="#0b0f14", panel="#11161d", raised="#1a212b", border="#263040",
                  text="#e6edf3", muted="#8b98a5", faint="#4a5664", accent="#4aa3ff",
                  ok="#3fb950", warn="#d29922", bad="#f85149", track="rgba(255,255,255,26)",
                  plot_bg="#0b0f14"),
    "light": Theme("light", bg="#eef1f5", panel="#ffffff", raised="#e4e8ee", border="#c9d1db",
                   text="#1b232c", muted="#5b6773", faint="#9aa5b1", accent="#1f6feb",
                   ok="#1a7f37", warn="#9a6700", bad="#cf222e", track="rgba(0,0,0,26)",
                   plot_bg="#ffffff", dark=False),
    "sunlight": Theme("sunlight", bg="#ffffff", panel="#ffffff", raised="#f0f0f0", border="#000000",
                      text="#000000", muted="#202020", faint="#606060", accent="#0050d0",
                      ok="#006b1a", warn="#a05a00", bad="#c00000", track="rgba(0,0,0,45)",
                      plot_bg="#ffffff", dark=False),
}

_current: Theme = THEMES["dark"]


def current() -> Theme:
    return _current


def color(token: str) -> QColor:
    """A theme colour as a ``QColor`` (accepts ``rgba(r,g,b,a)`` tokens)."""
    v = getattr(_current, token, None) or _current.extra.get(token, token)
    if isinstance(v, str) and v.startswith("rgba("):
        r, g, b, a = (int(x) for x in v[5:-1].split(","))
        return QColor(r, g, b, a)
    return QColor(v)


def stylesheet(t: Theme) -> str:
    big = t.name == "sunlight"
    border_w = 2 if big else 1
    return f"""
QMainWindow, QDialog {{ background: {t.bg}; }}
QWidget {{ color: {t.text}; }}
QToolTip {{ background: {t.raised}; color: {t.text}; border: 1px solid {t.border}; padding: 4px; }}
QMenuBar {{ background: {t.bg}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background: {t.accent}; color: white; }}
QMenu {{ background: {t.panel}; border: 1px solid {t.border}; padding: 4px; }}
QMenu::item {{ padding: 4px 18px; border-radius: 4px; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 8px; }}

QDockWidget {{ titlebar-close-icon: none; color: {t.muted}; }}
QDockWidget::title {{
    background: {t.bg}; padding: 3px 8px; text-align: left;
    border-bottom: 1px solid {t.border};
}}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {t.panel}; }}

QTabBar {{ background: {t.bg}; }}
QTabBar::tab {{
    background: transparent; color: {t.muted}; padding: 5px 12px; margin-right: 2px;
    border: none; border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{ color: {t.text}; border-bottom: 2px solid {t.accent}; }}
QTabBar::tab:hover {{ color: {t.text}; }}
QTabWidget::pane {{ border: 1px solid {t.border}; border-radius: 6px; }}

QPushButton, QToolButton {{
    background: {t.raised}; border: {border_w}px solid {t.border}; border-radius: 6px;
    padding: 4px 10px;
}}
QPushButton:hover, QToolButton:hover {{ border-color: {t.accent}; }}
QPushButton:pressed {{ background: {t.accent}; color: white; }}
QPushButton:disabled {{ color: {t.faint}; }}
QPushButton:checked {{ background: {t.accent}; color: white; border-color: {t.accent}; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {t.panel if t.dark else "#ffffff"}; border: {border_w}px solid {t.border};
    border-radius: 6px; padding: 3px 6px; selection-background-color: {t.accent};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border-color: {t.accent}; }}
QComboBox QAbstractItemView {{ background: {t.panel}; border: 1px solid {t.border}; }}

QTableWidget, QTableView, QTreeWidget, QTreeView, QListWidget {{
    background: {t.panel}; alternate-background-color: {t.raised};
    gridline-color: {t.border}; border: 1px solid {t.border}; border-radius: 6px;
}}
QHeaderView::section {{
    background: {t.bg}; color: {t.muted}; border: none; border-bottom: 1px solid {t.border};
    padding: 4px 6px; font-weight: 600;
}}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {t.border}; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {t.faint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QSplitter::handle {{ background: {t.border}; }}
QMainWindow::separator {{ background: {t.bg}; width: 4px; height: 4px; }}
QMainWindow::separator:hover {{ background: {t.accent}; }}
QStatusBar {{ background: {t.bg}; color: {t.muted}; border-top: 1px solid {t.border}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 6px; margin-top: 10px; padding-top: 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; color: {t.muted}; }}
"""


def palette(t: Theme) -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: t.panel,
        QPalette.ColorRole.WindowText: t.text,
        QPalette.ColorRole.Base: t.panel if t.dark else "#ffffff",
        QPalette.ColorRole.AlternateBase: t.raised,
        QPalette.ColorRole.Text: t.text,
        QPalette.ColorRole.Button: t.raised,
        QPalette.ColorRole.ButtonText: t.text,
        QPalette.ColorRole.Highlight: t.accent,
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.ToolTipBase: t.raised,
        QPalette.ColorRole.ToolTipText: t.text,
        QPalette.ColorRole.PlaceholderText: t.faint,
        QPalette.ColorRole.Link: t.accent,
    }
    for role, c in roles.items():
        pal.setColor(role, QColor(c))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(t.faint))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(t.faint))
    return pal


def apply(app: QApplication, name: str = "dark") -> Theme:
    """Switch the whole application to theme ``name`` (unknown names fall back to dark)."""
    global _current
    _current = THEMES.get(name, THEMES["dark"])
    app.setStyle("Fusion")
    app.setPalette(palette(_current))
    app.setStyleSheet(stylesheet(_current))
    try:
        import pyqtgraph as pg

        pg.setConfigOptions(background=_current.plot_bg, foreground=_current.muted)
    except ImportError:  # pragma: no cover - pyqtgraph is a dependency
        pass
    return _current
