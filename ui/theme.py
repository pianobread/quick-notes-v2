"""Shared QSS builder + system dark-mode detection.

Provides unified styling across all top-level windows (MainWindow, SettingsWindow,
CustomPresetDialog, EquationDialog).
"""
from __future__ import annotations

import re
from typing import Dict

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

# How see-through the controls are in a window that shows its backdrop (Acrylic or a
# translucent background). 0-255; the control's own colour is the theme's
# ``secondary_background``. Fields are a little firmer than buttons so typed text stays
# easy to read, and list/tab surfaces are the most transparent.
BUTTON_ALPHA = 50
BUTTON_HOVER_ALPHA = 175
BUTTON_PRESSED_ALPHA = 190
CHECKED_ALPHA = 200
CHECKED_HOVER_ALPHA = 230
FIELD_ALPHA = 50
SURFACE_ALPHA = 55

_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)(%?)\s*)?\)", re.IGNORECASE)


def with_alpha(color: str, alpha: int) -> str:
    """``color`` (``#rrggbb``, a colour name or ``rgb[a](...)``) as ``rgba(r,g,b,alpha)``.
    A colour that cannot be read is returned unchanged."""
    alpha = max(0, min(255, int(alpha)))
    m = _RGBA_RE.fullmatch(str(color).strip())
    if m:
        r, g, b = (min(255, int(m.group(i))) for i in (1, 2, 3))
        return f"rgba({r},{g},{b},{alpha})"
    c = QColor(str(color))
    if not c.isValid():
        return str(color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def contrast_color(color: str) -> str:
    """Return '#000000' or '#ffffff' for readable text contrast against ``color``."""
    c = QColor(str(color).strip())
    if not c.isValid():
        return "#ffffff"
    luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#000000" if luma > 155 else "#ffffff"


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
        QDialog[themedWindow="true"] { background-color: transparent; }
        QSplitter { background: transparent; }
    """


def build_stylesheet(theme: Dict[str, str], transparent_surfaces: bool = False) -> str:
    """Build the QSS used across every Quick Notes window/dialog from a
    resolved theme palette (see ``app.settings.resolve_theme``).

    ``transparent_surfaces`` is for windows that use ``ui.backdrop.BackdropMixin``.
    """
    return (_build_stylesheet(theme, translucent=transparent_surfaces)
            + (surface_overrides() if transparent_surfaces else ""))


def _build_stylesheet(theme: Dict[str, str], translucent: bool = False) -> str:
    bg = theme["background_color"]
    fg = theme["text_color"]
    sec_bg = theme["secondary_background"]
    border = theme["border_color"]
    accent = theme["accent_color"]
    hover_bg = theme["hover_bg"]
    checked_bg = theme["checked_bg"]
    checked_border = theme["checked_border"]
    selection_bg = theme["selection_bg"]

    checked_fg = contrast_color(accent)

    # Control fills. On a window that shows its backdrop they are partly transparent, so
    # Acrylic / the opacity setting show through buttons and fields as well; on a solid
    # window they are the plain theme colours.
    # Checked toggle buttons stay boldly filled with the accent colour so they never fade
    # into the background.
    if translucent:
        btn_bg = with_alpha(sec_bg, BUTTON_ALPHA)
        btn_hover_bg = with_alpha(sec_bg, BUTTON_HOVER_ALPHA)
        btn_pressed_bg = with_alpha(accent, BUTTON_PRESSED_ALPHA)
        btn_checked_bg = with_alpha(accent, CHECKED_ALPHA)
        btn_checked_hover_bg = with_alpha(accent, CHECKED_HOVER_ALPHA)
        field_bg = with_alpha(sec_bg, FIELD_ALPHA)
        surface_bg = with_alpha(sec_bg, SURFACE_ALPHA)
    else:
        btn_bg, btn_hover_bg, field_bg, surface_bg = sec_bg, hover_bg, sec_bg, bg
        btn_pressed_bg = with_alpha(accent, 190)
        btn_checked_bg = accent
        btn_checked_hover_bg = with_alpha(accent, 230)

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
            background-color: {btn_bg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px 10px;
            min-height: 20px;
        }}
        QPushButton:hover {{
            background-color: {btn_hover_bg};
            border: 1px solid {accent};
        }}
        QPushButton:pressed {{
            background-color: {btn_pressed_bg};
            color: {checked_fg};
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
            background-color: {btn_checked_bg};
            border: 1px solid {accent};
            color: {checked_fg};
            border-radius: 6px;
        }}
        QToolButton:checked:hover, QPushButton:checked:hover {{
            background-color: {btn_checked_hover_bg};
            border: 1px solid {accent};
            color: {checked_fg};
        }}
        QComboBox {{
            color: {fg};
            background-color: {btn_bg};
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
            background-color: {field_bg};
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
            background-color: {surface_bg};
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
        QCheckBox, QRadioButton {{
            color: {fg};
            background: transparent;
        }}
        QTabWidget::pane {{
            border: 1px solid {border};
            border-radius: 6px;
            background-color: {surface_bg};
            top: -1px;
        }}
        QTabBar::tab {{
            color: {fg};
            background-color: {btn_bg};
            border: 1px solid {border};
            border-bottom: none;
            border-top-left-radius: 6px;
            border-top-right-radius: 6px;
            padding: 4px 12px;
            margin-right: 2px;
        }}
        QTabBar::tab:hover {{
            background-color: {btn_hover_bg};
        }}
        QTabBar::tab:selected {{
            background-color: {btn_checked_bg};
            border-color: {accent};
            color: {checked_fg};
        }}
        QSlider::groove:horizontal {{
            height: 4px;
            border-radius: 2px;
            background-color: {field_bg};
            border: 1px solid {border};
        }}
        QSlider::sub-page:horizontal {{
            height: 4px;
            border-radius: 2px;
            background-color: {accent};
        }}
        QSlider::handle:horizontal {{
            width: 14px;
            margin: -6px 0;
            border-radius: 7px;
            background-color: {accent};
            border: 1px solid {border};
        }}
        QProgressBar {{
            color: {fg};
            background-color: {field_bg};
            border: 1px solid {border};
            border-radius: 6px;
            text-align: center;
        }}
        QProgressBar::chunk {{
            background-color: {accent};
            border-radius: 5px;
        }}
        QPlainTextEdit, QTextBrowser {{
            background-color: {field_bg};
            color: {fg};
            selection-background-color: {selection_bg};
            border: 1px solid {border};
            border-radius: 6px;
        }}
        QTableView, QTreeView {{
            background-color: {surface_bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            selection-background-color: {selection_bg};
            alternate-background-color: transparent;
        }}
        QHeaderView::section {{
            background-color: {btn_bg};
            color: {fg};
            border: none;
            padding: 3px 6px;
        }}
        QToolTip {{
            background-color: {sec_bg};
            color: {fg};
            border: 1px solid {border};
            padding: 3px;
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
