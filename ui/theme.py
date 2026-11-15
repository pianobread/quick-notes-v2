"""Shared QSS builder + system dark-mode detection.

Provides unified styling across all top-level windows (MainWindow, SettingsWindow,
CustomPresetDialog, EquationDialog).
"""
from __future__ import annotations

import re
from typing import Dict

from PySide6.QtCore import Qt
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

from app.palette import contrast as _contrast, parse_color as _parse_color


def on_accent_color(theme: Dict[str, str]) -> str:
    """The text / icon colour that reads best on the theme's accent fill: white or near-black,
    whichever has the higher WCAG contrast with it."""
    acc = _parse_color(str(theme.get("accent_color", "#4c9ffe")))
    return "#ffffff" if _contrast((255, 255, 255), acc) >= _contrast((27, 27, 27), acc) else "#1b1b1b"

# How see-through the controls are in a window that shows its backdrop (Acrylic or a
# translucent background). 0-255; the control's own colour is the theme's
# ``secondary_background``. Fields are a little firmer than buttons so typed text stays
# easy to read, and list/tab surfaces are the most transparent.
BUTTON_ALPHA = 105
BUTTON_HOVER_ALPHA = 175
FIELD_ALPHA = 125
SURFACE_ALPHA = 55

# Pop-ups (menus, drop-down lists, autocomplete lists) do NOT follow the window opacity or
# the backdrop style: they are either blurred (Acrylic, Windows) with a small see-through,
# or fully opaque. ``POPUP_FILL_ALPHA`` is the fill painted by the stylesheet when the
# pop-up is blurred (the Acrylic tint, ``POPUP_TINT_ALPHA``, adds to it); without Acrylic the
# fill is opaque. See ``ui/popup_surface.py``.
POPUP_FILL_ALPHA = 140
POPUP_TINT_ALPHA = 120
# The visual equation editor's field: only a little see-through, whatever the window opacity.
EDITOR_ALPHA = 200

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


def to_qcolor(color: str) -> QColor:
    """Like ``QColor(color)`` but also reads ``rgb[a](...)`` (alpha 0-255, 0-1 or a percentage)."""
    text = str(color).strip()
    m = _RGBA_RE.fullmatch(text)
    if not m:
        return QColor(text)
    r, g, b = (min(255, int(m.group(i))) for i in (1, 2, 3))
    a = 255
    if m.group(4) is not None:
        raw = float(m.group(4))
        if m.group(5) == "%":
            a = round(raw * 2.55)
        elif "." in m.group(4) and raw <= 1.0:
            a = round(raw * 255)
        else:
            a = round(raw)
    return QColor(r, g, b, max(0, min(255, a)))


def over(base: str, overlay: str, alpha: int = 255) -> str:
    """``overlay`` (e.g. a translucent hover colour) laid over ``base``, as one colour with
    ``alpha``. A QSS ``:hover`` fill replaces the background instead of laying over it, so
    rows of a see-through pop-up need the blended colour."""
    b, o = to_qcolor(base), to_qcolor(overlay)
    if not b.isValid() or not o.isValid():
        return str(overlay)
    k = o.alphaF()
    mix = [round(o.getRgb()[i] * k + b.getRgb()[i] * (1 - k)) for i in range(3)]
    return f"rgba({mix[0]},{mix[1]},{mix[2]},{max(0, min(255, int(alpha)))})"


_INDICATOR_PX = 16


def _indicator_image(kind: str, color: str, on_color: str = "#ffffff") -> str:
    """A small PNG for a checked check box (``check``) or radio button (``dot``), written once
    to a cache folder; QSS can only show an indicator mark from a file. Returns its path with
    forward slashes (what ``url()`` wants), or '' if it could not be written."""
    import hashlib
    import tempfile
    from pathlib import Path
    c, o = to_qcolor(color), to_qcolor(on_color)
    key = hashlib.sha1(f"{kind}{c.name()}{o.name()}".encode()).hexdigest()[:12]
    folder = Path(tempfile.gettempdir()) / "quick_notes_ui"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for scale, suffix in ((1, ""), (2, "@2x")):
            path = folder / f"{kind}_{key}{suffix}.png"
            if path.exists():
                continue
            px = _INDICATOR_PX * scale
            img = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if kind in ("up", "down"):
                pen = QPen(c)
                pen.setWidthF(1.8 * scale)
                pen.setCapStyle(pen.capStyle().RoundCap)
                pen.setJoinStyle(pen.joinStyle().RoundJoin)
                p.setPen(pen)
                s = px / 16.0
                pts = ((4.5, 9.5), (8, 6), (11.5, 9.5)) if kind == "up" else ((4.5, 6.5), (8, 10), (11.5, 6.5))
                p.drawPolyline([QPointF(x * s, y * s) for x, y in pts])
            elif kind == "check":
                pen = QPen(o)
                pen.setWidthF(2.0 * scale)
                pen.setCapStyle(pen.capStyle().RoundCap)
                pen.setJoinStyle(pen.joinStyle().RoundJoin)
                p.setPen(pen)
                s = px / 16.0
                p.drawPolyline([QPointF(x * s, y * s) for x, y in ((4, 8.5), (7, 11.5), (12, 5))])
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(c)
                r = 4.5 * scale
                p.drawEllipse(QRectF(px / 2 - r, px / 2 - r, 2 * r, 2 * r))
            p.end()
            img.save(str(path))
        return str(folder / f"{kind}_{key}.png").replace("\\", "/")
    except Exception:  # noqa: BLE001 - a missing mark must never break styling
        return ""


def stylesheet_parses(css: str) -> bool:
    """Whether Qt accepts ``css`` (it logs "Could not parse stylesheet" and ignores all of
    it otherwise). Needs a QApplication; without one the answer is assumed to be yes."""
    from PySide6.QtCore import qInstallMessageHandler
    from PySide6.QtWidgets import QWidget
    if QApplication.instance() is None:
        return True
    seen = []
    previous = qInstallMessageHandler(lambda _t, _c, message: seen.append(message))
    try:
        probe = QWidget()
        probe.setStyleSheet(css)
        probe.ensurePolished()
        probe.deleteLater()
    finally:
        qInstallMessageHandler(previous)
    return not any("parse stylesheet" in m.lower() for m in seen)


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
        /* Scroll areas inside a themed window that is not a QDialog (the in-place equation side
           panel): without this their viewport fills with the default palette colour. */
        QWidget[themedWindow="true"] QScrollArea,
        QWidget[themedWindow="true"] QScrollArea > QWidget,
        QWidget[themedWindow="true"] QScrollArea > QWidget > QWidget {
            background: transparent;
            background-color: transparent;
        }
    """


def build_stylesheet(theme: Dict[str, str], transparent_surfaces: bool = False,
                     images: bool = True) -> str:
    """Build the QSS used across every Quick Notes window/dialog from a
    resolved theme palette (see ``app.settings.resolve_theme``).

    ``transparent_surfaces`` is for windows that use ``ui.backdrop.BackdropMixin``.
    """
    return (_build_stylesheet(theme, translucent=transparent_surfaces, images=images)
            + (surface_overrides() if transparent_surfaces else ""))


def _build_stylesheet(theme: Dict[str, str], translucent: bool = False, images: bool = True) -> str:
    bg = theme["background_color"]
    fg = theme["text_color"]
    sec_bg = theme["secondary_background"]
    border = theme["border_color"]
    accent = theme["accent_color"]
    hover_bg = theme["hover_bg"]
    checked_bg = theme["checked_bg"]
    checked_border = theme["checked_border"]
    selection_bg = theme["selection_bg"]

    # Control fills. On a window that shows its backdrop they are partly transparent, so
    # Acrylic / the opacity setting show through buttons and fields as well; on a solid
    # window they are the plain theme colours.
    # Pop-ups: opaque unless the pop-up is blurred (``popupBlur`` property, set by
    # ui/popup_surface.py), then a firmer-than-controls see-through fill.
    popup_solid = with_alpha(sec_bg, 255)
    popup_glass = with_alpha(sec_bg, POPUP_FILL_ALPHA)
    popup_hover = over(sec_bg, hover_bg)
    popup_sel = over(sec_bg, selection_bg)
    border_dim = with_alpha(border, 90)
    divider = with_alpha(fg, 70)
    # Check boxes / radio buttons: an opaque box with an outline that is visible on every theme
    # (the text colour partly over the box), the accent when checked or hovered.
    box_bg = with_alpha(sec_bg, 255)
    box_edge = over(sec_bg, with_alpha(fg, 150))
    accent_c = to_qcolor(accent)
    on_accent = on_accent_color(theme)
    arrow = over(sec_bg, with_alpha(fg, 215))

    def img(kind: str, color: str, on_color: str = "#ffffff") -> str:
        path = _indicator_image(kind, color, on_color) if images else ""
        return f'image: url("{path}");' if path else ""

    check_rule = img("check", accent, on_accent)
    dot_rule = img("dot", accent)
    up_rule = img("up", arrow)
    down_rule = img("down", arrow)

    if translucent:
        btn_bg = with_alpha(sec_bg, BUTTON_ALPHA)
        btn_hover_bg = with_alpha(sec_bg, BUTTON_HOVER_ALPHA)
        field_bg = with_alpha(sec_bg, FIELD_ALPHA)
        surface_bg = with_alpha(sec_bg, SURFACE_ALPHA)
    else:
        btn_bg, btn_hover_bg, field_bg, surface_bg = sec_bg, hover_bg, sec_bg, bg

    return f"""
        QWidget {{
            color: {fg};
        }}
        QDialog {{
            background-color: {bg};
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
            background-color: {checked_bg};
        }}
        QPushButton:disabled {{
            color: {with_alpha(fg, 105)};
            border-color: {border_dim};
        }}
        QPushButton[primary="true"]:disabled {{
            background-color: {with_alpha(accent, 90)};
            border-color: {with_alpha(accent, 90)};
            color: {with_alpha(on_accent, 170)};
        }}
        QLabel#titleLabel {{
            color: {with_alpha(fg, 170)};
            font-size: 11px;
            font-weight: 600;
            letter-spacing: 0.3px;
        }}
        QPushButton[primary="true"] {{
            background-color: {accent};
            color: {on_accent};
            border: 1px solid {accent};
            font-weight: 600;
            padding: 4px 14px;
        }}
        QPushButton[primary="true"]:hover {{
            background-color: {over(accent, with_alpha("#ffffff", 40))};
            border: 1px solid {accent};
        }}
        QPushButton[primary="true"]:pressed {{
            background-color: {over(accent, with_alpha("#000000", 50))};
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
        QToolButton[menuButton="true"] {{
            padding: 2px 14px 2px 4px;
        }}
        QToolButton[noArrow="true"]::menu-indicator {{
            image: none;
            width: 0px;
        }}
        QToolButton[menuButton="true"]::menu-indicator {{
            subcontrol-origin: padding;
            subcontrol-position: center right;
            right: 3px;
        }}
        QToolBar QPushButton:hover, QToolBar QToolButton:hover, QToolButton:hover {{
            background-color: {hover_bg};
            border: 1px solid transparent;
            border-radius: 6px;
        }}
        QToolBar {{
            spacing: 1px;
            border: none;
        }}
        QToolBar::separator {{
            width: 1px;
            background: {divider};
            margin: 4px 4px;
        }}
        QPushButton:focus, QToolButton:focus {{
            border: 1px solid {accent};
        }}
        QListWidget:focus {{
            border: 1px solid {accent};
        }}
        QLabel#emptyHint {{
            color: {with_alpha(fg, 130)};
            background: transparent;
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
        QComboBoxPrivateContainer {{
            background: transparent;
            border: none;
            padding: 0px;
            margin: 0px;
        }}
        QComboBox QAbstractItemView {{
            background-color: {popup_solid};
            color: {fg};
            selection-background-color: {popup_sel};
            border: 1px solid {border};
            border-radius: 8px;
            padding: 4px;
            outline: none;
        }}
        QComboBoxPrivateContainer[popupBlur="true"] QAbstractItemView {{
            background-color: {popup_glass};
        }}
        QComboBox QAbstractItemView::item {{
            border-radius: 4px;
            padding: 4px 8px;
            min-height: 20px;
        }}
        QComboBox QAbstractItemView::item:hover {{
            background-color: {popup_hover};
        }}
        QComboBox QAbstractItemView::item:selected {{
            background-color: {popup_sel};
            color: {fg};
        }}
        QMenu {{
            background-color: {popup_solid};
            color: {fg};
            border: 1px solid {border};
            border-radius: 8px;
            padding: 4px;
        }}
        QMenu[popupBlur="true"] {{
            background-color: {popup_glass};
        }}
        QMenu::item {{
            border-radius: 4px;
            padding: 4px 16px;
        }}
        QMenu::item:selected {{
            background-color: {popup_sel};
            color: {fg};
        }}
        QMenu::separator {{
            height: 1px;
            background: {border};
            margin: 4px 6px;
        }}
        QListWidget#popupList {{
            background-color: {popup_solid};
            color: {fg};
            border: 1px solid {border};
            border-radius: 8px;
            padding: 3px;
            outline: none;
        }}
        QListWidget#popupList[popupBlur="true"] {{
            background-color: {popup_glass};
        }}
        QListWidget#popupList::item {{
            border-radius: 4px;
            padding: 3px 6px;
            margin: 0px;
        }}
        QListWidget#popupList::item:hover {{
            background-color: {popup_hover};
        }}
        QListWidget#popupList::item:selected {{
            background-color: {popup_sel};
            color: {fg};
        }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit {{
            placeholder-text-color: {with_alpha(fg, 120)};
            background-color: {field_bg};
            color: {fg};
            border: 1px solid {border};
            border-radius: 6px;
            padding: 4px 8px;
            min-height: 20px;
        }}
        QComboBox::down-arrow {{
            {down_rule}
            width: 12px;
            height: 12px;
        }}
        QSpinBox::up-button, QDoubleSpinBox::up-button {{
            subcontrol-origin: border;
            subcontrol-position: top right;
            width: 20px;
            border: none;
            border-top-right-radius: 5px;
            background: transparent;
        }}
        QSpinBox::down-button, QDoubleSpinBox::down-button {{
            subcontrol-origin: border;
            subcontrol-position: bottom right;
            width: 20px;
            border: none;
            border-bottom-right-radius: 5px;
            background: transparent;
        }}
        QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
        QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
            background-color: {hover_bg};
        }}
        QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
            {up_rule}
            width: 12px;
            height: 12px;
        }}
        QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
            {down_rule}
            width: 12px;
            height: 12px;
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
            border-radius: 6px;
            padding: 4px 6px;
            margin: 1px 2px;
        }}
        QListWidget::item:selected {{
            background-color: {selection_bg};
            color: {fg};
            border-radius: 6px;
        }}
        QListWidget::item:hover {{
            background-color: {hover_bg};
        }}
        /* Must come after :hover, or hovering a selected row hides its selection colour. */
        QListWidget::item:selected:hover {{
            background-color: {selection_bg};
        }}
        QSplitter::handle {{
            background-color: {border_dim};
        }}
        QCheckBox, QRadioButton {{
            color: {fg};
            background: transparent;
            spacing: 8px;
        }}
        QCheckBox::indicator, QRadioButton::indicator {{
            width: {_INDICATOR_PX}px;
            height: {_INDICATOR_PX}px;
            background-color: {box_bg};
            border: 1px solid {box_edge};
        }}
        QCheckBox::indicator {{
            border-radius: 4px;
        }}
        QRadioButton::indicator {{
            border-radius: 9px;
        }}
        QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
            border: 1px solid {accent};
        }}
        QCheckBox::indicator:checked {{
            background-color: {accent};
            border: 1px solid {accent};
            {check_rule}
        }}
        QRadioButton::indicator:checked {{
            background-color: {box_bg};
            border: 1px solid {accent};
            {dot_rule}
        }}
        QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{
            border: 1px solid {border};
            background-color: {with_alpha(sec_bg, 120)};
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
            background-color: {checked_bg};
            border-color: {checked_border};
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
            QScrollBar[reveal="off"]::handle:horizontal {{
            background: transparent;
        }}
        QScrollBar[reveal="dim"]::handle:horizontal {{
            background: {border_dim};
        }}
        QFrame#toolbarDivider {{
            background-color: {divider};
            border: none;
            min-height: 1px;
            max-height: 1px;
        }}
    """
