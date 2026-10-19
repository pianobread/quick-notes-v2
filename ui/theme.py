"""Shared QSS builder + system dark-mode detection.

Provides unified styling across all top-level windows (MainWindow, SettingsWindow,
CustomPresetDialog, EquationDialog).
"""
from __future__ import annotations

from typing import Dict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication


def detect_dark_system() -> bool:
    """Best-effort check of whether the OS is currently in dark mode."""
    app = QApplication.instance()
    if app is None:
        return True
    try:
        return app.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return True


def surface_overrides() -> str:
    """Extra QSS for windows that paint their own (possibly translucent) background:
    the big surfaces must not cover it with an opaque fill, or the window opacity,
    Acrylic and Mica would only show around the edges."""
    return """
        QTextEdit, QListWidget { background-color: transparent; }
        QDialog { background-color: transparent; }
        QSplitter { background: transparent; }
    """


def build_stylesheet(theme: Dict[str, str], transparent_surfaces: bool = False) -> str:
    """Build the QSS used across every Quick Notes window/dialog from a
    resolved theme palette (see ``app.settings.resolve_theme``).

    ``transparent_surfaces`` is for windows that use ``ui.backdrop.BackdropMixin``.
    """
    return _build_stylesheet(theme) + (surface_overrides() if transparent_surfaces else "")


def _build_stylesheet(theme: Dict[str, str]) -> str:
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
            border-radius: 8px;
        }}
        QDialog QScrollArea, QDialog QScrollArea > QWidget, QDialog QScrollArea > QWidget > QWidget {{
            background: transparent;
            background-color: transparent;
        }}
        QTextEdit {{
            background-color: {bg};
            color: {fg};
            selection-background-color: {selection_bg};
            border: none;
        }}
        QLabel {{
            color: {fg};
            background: transparent;
        }}
        QGroupBox {{
            color: {fg};
            border: 1px solid {border};
            border-radius: 8px;
            margin-top: 10px;
            padding-top: 8px;
            background-color: transparent;
        }}
        QGroupBox::title {{
            subcontrol-origin: margin;
            left: 8px;
            padding: 0 4px;
            background: transparent;
        }}
        QPushButton {{
            color: {fg};
            background-color: {sec_bg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px 10px;
            min-height: 20px;
        }}
        QPushButton:hover {{
            background-color: {hover_bg};
            border: 1px solid {accent};
        }}
        QPushButton:pressed {{
            background-color: {checked_bg};
        }}
        QPushButton:disabled {{
            opacity: 0.5;
            color: #888888;
            border-color: {border};
        }}
        #titleBrowseBtn, #titleSettingsBtn, #titleCloseBtn {{
            color: {fg};
            background: transparent;
            border: none;
            border-radius: 4px;
            padding: 0px;
            margin: 0px;
            min-height: 0px;
            min-width: 0px;
            font-size: 13px;
        }}
        #titleBrowseBtn:hover, #titleSettingsBtn:hover {{
            background-color: {hover_bg};
            border: none;
        }}
        #titleCloseBtn:hover {{
            background-color: rgba(232, 17, 35, 0.85);
            color: #ffffff;
            border: none;
        }}
        QToolBar QPushButton, QToolBar QToolButton, QToolButton {{
            color: {fg};
            background: transparent;
            border: 1px solid transparent;
            border-radius: 6px;
            padding: 2px 4px;
            min-height: 0px;
            min-width: 0px;
        }}
        QToolBar QPushButton:hover, QToolBar QToolButton:hover, QToolButton:hover {{
            background-color: {hover_bg};
            border: 1px solid transparent;
            border-radius: 6px;
        }}
        QToolButton:checked, QPushButton:checked {{
            background-color: {checked_bg};
            border: 1px solid {checked_border};
            border-radius: 6px;
        }}
        QToolButton:checked:hover, QPushButton:checked:hover {{
            background-color: {checked_bg};
            border: 1px solid {accent};
        }}
        QComboBox {{
            color: {fg};
            background-color: {sec_bg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px 8px;
            min-height: 20px;
        }}
        QComboBox:hover {{
            border: 1px solid {accent};
        }}
        QComboBox:on {{
            border: 1px solid {accent};
            border-radius: 6px;
        }}
        QComboBox::drop-down {{
            border: none;
            background: transparent;
            width: 20px;
            border-top-right-radius: 6px;
            border-bottom-right-radius: 6px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {sec_bg};
            color: {fg};
            selection-background-color: {selection_bg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px;
            outline: none;
        }}
        QComboBox QAbstractItemView::item {{
            border-radius: 4px;
            padding: 4px 8px;
            min-height: 20px;
        }}
        QComboBox QAbstractItemView::item:hover {{
            background-color: {hover_bg};
        }}
        QComboBox QAbstractItemView::item:selected {{
            background-color: {selection_bg};
            color: {fg};
        }}
        QMenu {{
            background-color: {sec_bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 8px;
            padding: 4px;
        }}
        QMenu::item {{
            border-radius: 4px;
            padding: 4px 16px;
        }}
        QMenu::item:selected {{
            background-color: {selection_bg};
            color: {fg};
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {{
            background-color: {sec_bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px 8px;
            min-height: 20px;
        }}
        QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
        QKeySequenceEdit:focus, QComboBox:focus {{
            border: 1px solid {accent};
            border-radius: 6px;
        }}
        QListWidget {{
            background-color: {bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 2px;
        }}
        QListWidget::item {{
            border-radius: 4px;
            padding: 4px 6px;
            margin: 1px 0;
        }}
        QListWidget::item:selected {{
            background-color: {selection_bg};
            color: {fg};
            border-radius: 4px;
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
        QScrollBar:vertical {{
            background: transparent;
            width: 8px;
            margin: 2px 0;
            border-radius: 4px;
        }}
        QScrollBar::handle:vertical {{
            background: {border};
            min-height: 24px;
            border-radius: 4px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {accent};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
            background: none;
        }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: none;
        }}
        QScrollBar:horizontal {{
            background: transparent;
            height: 8px;
            margin: 0 2px;
            border-radius: 4px;
        }}
        QScrollBar::handle:horizontal {{
            background: {border};
            min-width: 24px;
            border-radius: 4px;
        }}
        QScrollBar::handle:horizontal:hover {{
            background: {accent};
        }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
            background: none;
        }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: none;
        }}
    """
