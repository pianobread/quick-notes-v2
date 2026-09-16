"""Shared QSS builder + system dark-mode detection.

Why this exists: Qt style sheets only cascade to widgets living inside the
*same* top-level window. A QDialog created with ``QDialog(parent)`` is
still its own top-level window - passing ``parent`` only affects stacking
order and lifetime, not styling - so it does NOT inherit a style sheet set
on the parent via ``setStyleSheet()``.

Previously only ``MainWindow`` had a stylesheet applied to it, built
inline inside ``apply_settings()``. Every dialog (Settings, the
custom-preset editor, the equation dialog) therefore fell back silently
to the plain default Qt/OS look - usually a plain white-or-gray panel
with black text - no matter which theme/preset was active. That is the
"hardcoded black" the settings window showed.

The fix is to build the stylesheet once, here, from a resolved theme
palette (``app.settings.resolve_theme``), and apply it explicitly to
every top-level window: MainWindow *and* each dialog it opens.
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication


def detect_dark_system() -> bool:
    """Best-effort check of whether the OS is currently in dark mode.

    Falls back to assuming dark, matching the app's default preset, if
    the platform can't tell us (e.g. no QApplication instance yet).
    """
    app = QApplication.instance()
    if app is None:
        return True
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return True


def build_stylesheet(theme: Dict[str, str]) -> str:
    """Build the QSS used across every Quick Notes window/dialog from a
    resolved theme palette (see ``app.settings.resolve_theme``).

    Used by MainWindow itself, and passed explicitly to every dialog it
    opens (SettingsWindow, CustomPresetDialog, EquationDialog) so the
    whole application reflects the chosen theme, not just the main
    window.
    """
    bg = theme["background_color"]
    fg = theme["text_color"]
    sec_bg = theme["secondary_background"]
    border = theme["border_color"]
    accent = theme["accent_color"]
    hover_bg = theme["hover_bg"]
    checked_bg = theme["checked_bg"]
    checked_border = theme["checked_border"]
    selection_bg = theme["selection_bg"]

    return f"""
        QWidget {{
            color: {fg};
        }}
        QDialog {{
            background-color: {bg};
        }}
        QTextEdit {{
            background-color: {bg};
            color: {fg};
            selection-background-color: {selection_bg};
            border: none;
        }}
        QLabel {{
            color: {fg};
        }}
        QGroupBox {{
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            margin-top: 10px;
            padding-top: 8px;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 8px;
            padding: 0 4px;
        }}
        QPushButton, QToolButton {{
            color: {fg};
            background: transparent;
            border: 1px solid transparent;
            border-radius: 4px;
        }}
        QPushButton:hover, QToolButton:hover {{
            background-color: {hover_bg};
            border-radius: 4px;
        }}
        QToolButton:checked, QPushButton:checked {{
            background-color: {checked_bg};
            border: 1px solid {checked_border};
            border-radius: 4px;
        }}
        QToolButton:checked:hover, QPushButton:checked:hover {{
            background-color: {checked_bg};
            border: 1px solid {accent};
        }}
        QComboBox {{
            color: {fg};
            background-color: {sec_bg};
            border: 1px solid {border};
            border-radius: 4px;
            padding: 2px 4px;
        }}
        QComboBox:on {{
            border: 1px solid {accent};
            border-radius: 4px;
        }}
        QComboBox::drop-down {{
            border: none;
            background: transparent;
            width: 18px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {bg};
            color: {fg};
            selection-background-color: {selection_bg};
            border: 1px solid {border};
            outline: none;
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {{
            background-color: {sec_bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 4px;
            padding: 4px;
        }}
        QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
        QKeySequenceEdit:focus, QComboBox:focus {{
            border: 1px solid {accent};
            border-radius: 4px;
        }}
        QListWidget {{
            background-color: {bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 4px;
        }}
        QListWidget::item:selected {{
            background-color: {selection_bg};
            color: {fg};
            border-radius: 3px;
        }}
        QListWidget::item:hover {{
            background-color: {hover_bg};
        }}
        QSplitter::handle {{
            background-color: {border};
        }}
        QCheckBox {{
            color: {fg};
        }}
    """
