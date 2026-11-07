"""Theme creator: make or edit a custom colour theme.

Pick a **primary** colour (and optionally a **secondary** one), choose a colour **harmony**
(complementary, analogous, triadic ...), a **style** (as picked, pastel, vivid, muted, deep) and a
dark or light **mode**, and the whole palette is generated and kept readable (``app/scheme.py``,
``app/palette.py``). Every harmony is shown as a small live preview so the choice is made by
looking. The individual colours can still be fine-tuned by hand.

The public API is unchanged: ``CustomPresetDialog(parent, preset_name, palette, existing)`` and
``result_preset() -> (name, palette)``.
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app import scheme
from app.palette import contrast, derive_palette, derived_keys, is_dark, parse_color
from app.settings import DEFAULT_PRESETS
from ui.themed_dialog import ThemedDialog
from ui.theme import to_qcolor

# Colours that can be fine-tuned by hand (the two accents are set in the generator row).
_FINE_FIELDS: list[tuple[str, str]] = [
    ("background_color", "Background"),
    ("text_color", "Text"),
    ("secondary_background", "Panels"),
    ("border_color", "Borders"),
    ("hover_bg", "Hover"),
]
_GENERATED_KEYS = ("text_color", "accent_color", "secondary_accent") + derived_keys()


def _q(color: str, alpha: Optional[float] = None) -> QColor:
    c = to_qcolor(color)
    if alpha is not None:
        c.setAlphaF(alpha)
    return c


def _swatch_style(hex_color: str) -> str:
    c = QColor(hex_color)
    text = "#111111" if (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 140 else "#ffffff"
    return (f"QPushButton {{ background-color: {hex_color}; color: {text}; border: 1px solid rgba(128,128,128,160);"
            f" border-radius: 6px; padding: 4px 10px; font-weight: 600; }}"
            f"QPushButton:hover {{ border: 2px solid {text}; }}"
            f"QPushButton:disabled {{ background-color: {hex_color}; color: {text}; border: 1px dashed rgba(128,128,128,160); }}")


class _SchemeCard(QAbstractButton):
    """A checkable card showing one generated palette as a tiny note window."""

    def __init__(self, key: str, label: str, parent=None):
        super().__init__(parent)
        self.key = key
        self._label = label
        self._pal: Dict[str, str] = {}
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{label} colour scheme")
        self.setToolTip(next((h[3] for h in scheme.HARMONIES if h[0] == key), label))
        self.setMinimumSize(112, 92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(96)

    def set_palette(self, pal: Dict[str, str]) -> None:
        self._pal = pal
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(124, 96)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._pal:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(r, 9, 9)
        p.fillPath(path, _q(pal["background_color"]))
        p.save()
        p.setClipPath(path)
        body = QRectF(r.left(), r.top(), r.width(), r.height() - 20)
        # list pane
        side = QRectF(body.left(), body.top(), body.width() * 0.34, body.height())
        p.fillRect(side, _q(pal["secondary_background"]))
        row = QRectF(side.left() + 5, side.top() + 8, side.width() - 10, 9)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(3):
            if i == 1:
                p.setBrush(_q(pal["selection_bg"]))
                p.drawRoundedRect(row.adjusted(-2, -2, 2, 2), 3, 3)
            p.setBrush(_q(pal["text_color"], 0.55))
            p.drawRoundedRect(QRectF(row.left() + 2, row.top() + 3, row.width() * (0.8 - 0.15 * i), 3), 1.5, 1.5)
            row.translate(0, 15)
        # editor pane
        ex = side.right() + 8
        ew = body.right() - ex - 8
        p.setBrush(_q(pal["text_color"], 0.95))
        p.drawRoundedRect(QRectF(ex, body.top() + 9, ew * 0.62, 5), 2.5, 2.5)
        p.setBrush(_q(pal["text_color"], 0.4))
        for i, frac in enumerate((0.95, 0.8)):
            p.drawRoundedRect(QRectF(ex, body.top() + 21 + i * 8, ew * frac, 3), 1.5, 1.5)
        p.setBrush(_q(pal["accent_color"]))
        p.drawRoundedRect(QRectF(ex, body.bottom() - 17, ew * 0.38, 10), 5, 5)
        p.setBrush(_q(pal["secondary_accent"] if pal.get("secondary_accent") else pal["accent_color"]))
        p.drawEllipse(QRectF(ex + ew * 0.38 + 6, body.bottom() - 17, 10, 10))
        p.restore()
        # label
        font = QFont(self.font())
        font.setPointSizeF(max(7.5, font.pointSizeF() * 0.88))
        font.setBold(self.isChecked())
        p.setFont(font)
        p.setPen(_q(pal["text_color"]))
        p.drawText(QRectF(r.left() + 4, r.bottom() - 20, r.width() - 8, 20),
                   int(Qt.AlignmentFlag.AlignCenter), self._label)
        # border / selection ring
        ring = _q(pal["accent_color"]) if self.isChecked() else _q(pal["border_color"])
        pen = QPen(ring)
        pen.setWidthF(2.5 if self.isChecked() else 1.0)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 9, 9)
        if self.hasFocus():
            pen = QPen(_q(pal["text_color"], 0.8))
            pen.setStyle(Qt.PenStyle.DotLine)
            p.setPen(pen)
            p.drawRoundedRect(r.adjusted(-1.5, -1.5, 1.5, 1.5), 10, 10)


class _ThemePreview(QWidget):
    """A larger mock of the note window in the palette being built, with a contrast read-out."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pal: Dict[str, str] = {}
        self.setMinimumHeight(176)
        self.setAccessibleName("Theme preview")

    def set_palette(self, pal: Dict[str, str]) -> None:
        self._pal = dict(pal)
        self.update()

    def _ratio_line(self) -> str:
        pal = self._pal
        bg = parse_color(pal["background_color"])

        def badge(name: str, rgb) -> str:
            ratio = contrast(parse_color(rgb), bg)
            return f"{name} {ratio:.1f}:1 {'✓' if ratio >= 4.5 else ('~' if ratio >= 3 else '✗')}"
        parts = [badge("Text", pal["text_color"]), badge("Primary", pal["accent_color"])]
        if pal.get("secondary_accent"):
            parts.append(badge("Secondary", pal["secondary_accent"]))
        return "   ".join(parts)

    def paintEvent(self, _event) -> None:  # noqa: N802
        if not self._pal:
            return
        pal = self._pal
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        full = QPainterPath()
        full.addRoundedRect(r, 10, 10)
        p.fillPath(full, _q(pal["background_color"]))
        p.save()
        p.setClipPath(full)
        info_h = 22
        body = QRectF(r.left(), r.top(), r.width(), r.height() - info_h)
        base = QFont(self.font())
        small = QFont(base)
        small.setPointSizeF(max(7.5, base.pointSizeF() * 0.9))

        # title bar
        p.setFont(small)
        p.setPen(_q(pal["text_color"], 0.7))
        p.drawText(QRectF(body.left() + 12, body.top(), 120, 26), int(Qt.AlignmentFlag.AlignVCenter), "Quick Notes")

        # list pane
        side = QRectF(body.left() + 8, body.top() + 28, body.width() * 0.3, body.height() - 36)
        p.setPen(QPen(_q(pal["border_color"]), 1))
        p.setBrush(_q(pal["secondary_background"], 0.7))
        p.drawRoundedRect(side, 6, 6)
        p.setPen(Qt.PenStyle.NoPen)
        for i, (title, w) in enumerate((("Physics revision", 0.7), ("Groceries", 0.5), ("Meeting notes", 0.62))):
            row = QRectF(side.left() + 5, side.top() + 6 + i * 22, side.width() - 10, 19)
            if i == 1:
                p.setBrush(_q(pal["selection_bg"]))
                p.drawRoundedRect(row, 5, 5)
            p.setFont(small)
            p.setPen(_q(pal["text_color"]))
            p.drawText(row.adjusted(7, 0, -4, 0), int(Qt.AlignmentFlag.AlignVCenter), title)
            p.setPen(Qt.PenStyle.NoPen)

        # toolbar
        tx = side.right() + 12
        for i in range(5):
            cell = QRectF(tx + i * 24, body.top() + 30, 20, 18)
            if i == 0:
                p.setBrush(_q(pal["checked_bg"]))
                pen = QPen(_q(pal["checked_border"]))
                p.setPen(pen)
                p.drawRoundedRect(cell, 4, 4)
                p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_q(pal["text_color"], 0.8))
            p.drawRoundedRect(QRectF(cell.center().x() - 4, cell.center().y() - 1.5, 8, 3), 1.5, 1.5)
        p.setPen(QPen(_q(pal["border_color"]), 1))
        p.drawLine(int(side.right() + 8), int(body.top() + 54), int(body.right() - 8), int(body.top() + 54))

        # text
        big = QFont(base)
        big.setPointSizeF(base.pointSizeF() * 1.35)
        big.setBold(True)
        p.setFont(big)
        p.setPen(_q(pal["text_color"]))
        p.drawText(QRectF(tx, body.top() + 58, body.right() - tx - 10, 26), int(Qt.AlignmentFlag.AlignVCenter),
                   "Physics revision")
        p.setFont(small)
        p.drawText(QRectF(tx, body.top() + 86, body.right() - tx - 10, 18), int(Qt.AlignmentFlag.AlignVCenter),
                   "Key ideas for Thursday, with")
        sel_w = p.fontMetrics().horizontalAdvance("energy")
        lead = p.fontMetrics().horizontalAdvance("Key ideas for Thursday, with ")
        p.fillRect(QRectF(tx + lead - 1, body.top() + 88, sel_w + 2, 14), _q(pal["selection_bg"]))
        p.setPen(_q(pal["text_color"]))
        p.drawText(QRectF(tx + lead, body.top() + 86, sel_w + 4, 18), int(Qt.AlignmentFlag.AlignVCenter), "energy")
        p.setPen(_q(pal["accent_color"]))
        p.drawText(QRectF(tx, body.top() + 104, 120, 18), int(Qt.AlignmentFlag.AlignVCenter), "a link in the primary")

        # button
        btn = QRectF(body.right() - 64, body.bottom() - 28, 54, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_q(pal["accent_color"]))
        p.drawRoundedRect(btn, 6, 6)
        acc = parse_color(pal["accent_color"])
        on = (255, 255, 255) if contrast((255, 255, 255), acc) >= contrast((27, 27, 27), acc) else (27, 27, 27)
        p.setPen(QColor(*on))
        f = QFont(small)
        f.setBold(True)
        p.setFont(f)
        p.drawText(btn, int(Qt.AlignmentFlag.AlignCenter), "New")
        p.restore()

        # contrast read-out
        p.setFont(small)
        p.setPen(_q(pal["text_color"], 0.75))
        p.drawText(QRectF(r.left() + 12, r.bottom() - info_h, r.width() - 24, info_h),
                   int(Qt.AlignmentFlag.AlignVCenter), self._ratio_line())
        pen = QPen(_q(pal["border_color"]))
        pen.setWidthF(1)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 10, 10)


class CustomPresetDialog(ThemedDialog):
    """Create or edit a custom colour theme."""

    def __init__(
        self,
        parent=None,
        preset_name: str = "",
        palette: Optional[Dict[str, str]] = None,
        existing_custom_presets: Optional[Dict[str, Dict[str, str]]] = None,
    ):
        super().__init__(parent, title="New theme" if not preset_name else f"Edit ‘{preset_name}’")
        self.setMinimumWidth(600)

        editing = bool(preset_name)
        self._palette: Dict[str, str] = dict(palette or DEFAULT_PRESETS["dark"])
        self._existing = existing_custom_presets or {}
        self._auto = (not editing) or self._palette.get("auto") == "1"
        self._busy = True                      # no regeneration while the controls are being filled in

        accent0 = self._palette.get("accent_color", "#4c9ffe")
        self._primary = accent0
        self._secondary_manual: Optional[str] = None
        saved = str(self._palette.get("scheme", "")).split("|")
        self._harmony = saved[0] if len(saved) == 3 and saved[0] in scheme.HARMONY_KEYS else "complementary"
        self._style = saved[1] if len(saved) == 3 and saved[1] in scheme.STYLES else "picked"
        self._mode = saved[2] if len(saved) == 3 and saved[2] in scheme.MODES else (
            "dark" if is_dark(parse_color(self._palette.get("background_color", "#1e1e1e"))) else "light")
        self._has_scheme = len(saved) == 3
        if editing and not self._palette.get("scheme") and self._palette.get("secondary_accent"):
            self._secondary_manual = self._palette["secondary_accent"]
        if not editing:
            self._palette = scheme.generate(self._primary, self._harmony, self._style, self._mode)
            self._has_scheme = True

        outer = self.body_layout()
        outer.setSpacing(10)

        # ── name + start-from ──
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("Name"))
        self._name_edit = QLineEdit(preset_name)
        self._name_edit.setPlaceholderText("My theme")
        self._name_edit.setAccessibleName("Theme name")
        top.addWidget(self._name_edit, 1)
        top.addWidget(QLabel("Start from"))
        self._dup_combo = QComboBox()
        self._dup_combo.setAccessibleName("Start from an existing theme")
        self._dup_combo.addItem("—", None)
        for key, p in {**DEFAULT_PRESETS, **self._existing}.items():
            self._dup_combo.addItem(p.get("name", key), key)
        self._dup_combo.activated.connect(self._apply_duplicate)
        top.addWidget(self._dup_combo)
        outer.addLayout(top)

        # ── generator controls ──
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        self._primary_btn = QPushButton()
        self._primary_btn.setAccessibleName("Primary colour")
        self._primary_btn.setToolTip("The main accent: buttons, links and focus")
        self._primary_btn.clicked.connect(self._pick_primary)
        self._secondary_btn = QPushButton()
        self._secondary_btn.setAccessibleName("Secondary colour")
        self._secondary_btn.setToolTip("The second accent: text selection and active toggles")
        self._secondary_btn.clicked.connect(self._pick_secondary)
        self._secondary_auto = QCheckBox("Match harmony")
        self._secondary_auto.setToolTip("Let the chosen harmony pick the secondary colour")
        self._secondary_auto.toggled.connect(self._on_secondary_auto)
        self._surprise = QPushButton("Surprise me")
        self._surprise.setToolTip("Try a random primary colour")
        self._surprise.clicked.connect(self._on_surprise)

        grid.addWidget(QLabel("Primary"), 0, 0)
        grid.addWidget(self._primary_btn, 0, 1)
        grid.addWidget(QLabel("Secondary"), 0, 2)
        sec_row = QHBoxLayout()
        sec_row.setSpacing(8)
        sec_row.addWidget(self._secondary_btn, 1)
        sec_row.addWidget(self._secondary_auto)
        grid.addLayout(sec_row, 0, 3)

        self._style_combo = QComboBox()
        self._style_combo.setAccessibleName("Style")
        for key in scheme.STYLE_KEYS:
            self._style_combo.addItem(scheme.STYLES[key].label, key)
        self._style_combo.setCurrentIndex(scheme.STYLE_KEYS.index(self._style))
        self._style_combo.activated.connect(self._on_style)
        grid.addWidget(QLabel("Style"), 1, 0)
        grid.addWidget(self._style_combo, 1, 1)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self._mode_group = QButtonGroup(self)
        self._mode_buttons: Dict[str, QPushButton] = {}
        for key, label in (("dark", "Dark"), ("light", "Light")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == self._mode)
            b.setAccessibleName(f"{label} background")
            self._mode_group.addButton(b)
            self._mode_buttons[key] = b
            b.clicked.connect(lambda _c=False, k=key: self._on_mode(k))
            mode_row.addWidget(b, 1)
        grid.addWidget(QLabel("Mode"), 1, 2)
        grid.addLayout(mode_row, 1, 3)
        outer.addLayout(grid)

        # ── harmony gallery ──
        head = QHBoxLayout()
        head.addWidget(QLabel("Colour harmony"))
        head.addStretch(1)
        head.addWidget(self._surprise)
        outer.addLayout(head)
        gallery = QGridLayout()
        gallery.setSpacing(8)
        self._cards: Dict[str, _SchemeCard] = {}
        self._card_group = QButtonGroup(self)
        self._card_group.setExclusive(True)
        for i, (key, label, _off, _help) in enumerate(scheme.HARMONIES):
            card = _SchemeCard(key, label)
            card.clicked.connect(lambda _c=False, k=key: self._on_harmony(k))
            self._card_group.addButton(card)
            self._cards[key] = card
            gallery.addWidget(card, i // 3, i % 3)
        outer.addLayout(gallery)

        # ── live preview ──
        self._preview = _ThemePreview()
        outer.addWidget(self._preview)

        # ── fine-tune ──
        self._fine_toggle = QPushButton("Fine-tune colours ▸")
        self._fine_toggle.setCheckable(True)
        self._fine_toggle.setFlat(True)
        self._fine_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fine_toggle.toggled.connect(self._on_fine_toggled)
        outer.addWidget(self._fine_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self._fine = QWidget()
        fine = QGridLayout(self._fine)
        fine.setContentsMargins(0, 0, 0, 0)
        fine.setHorizontalSpacing(10)
        fine.setVerticalSpacing(6)
        self._colour_buttons: Dict[str, QPushButton] = {}
        for i, (field, label) in enumerate(_FINE_FIELDS):
            btn = QPushButton()
            btn.setAccessibleName(label)
            btn.clicked.connect(lambda _c=False, f=field: self._pick_colour(f))
            self._colour_buttons[field] = btn
            fine.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            fine.addWidget(btn, i // 2, (i % 2) * 2 + 1)
        fine.setColumnStretch(1, 1)
        fine.setColumnStretch(3, 1)
        self._auto_check = QCheckBox("Work out panels, borders and hover from the background")
        self._auto_check.setChecked(self._auto)
        self._auto_check.toggled.connect(self._on_auto_toggled)
        fine.addWidget(self._auto_check, 3, 0, 1, 4)
        self._fine.setVisible(False)
        outer.addWidget(self._fine)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._busy = False
        self._secondary_auto.blockSignals(True)
        self._secondary_auto.setChecked(self._secondary_manual is None)
        self._secondary_auto.blockSignals(False)
        self._sync_auto_state()
        self._refresh_all()

    # ── generation ──

    def _generate(self) -> None:
        if self._busy:
            return
        name = self._palette.get("name", "")
        self._palette = scheme.generate(self._primary, self._harmony, self._style, self._mode,
                                        secondary=self._secondary_manual)
        self._palette["name"] = name
        self._has_scheme = True
        self._refresh_all()

    def _rederive(self) -> None:
        """Rebuild the colours that depend on the background / text / accents after a hand edit."""
        derived = derive_palette(
            self._palette.get("background_color", "#1e1e1e"),
            accent=self._palette.get("accent_color"),
            text=self._palette.get("text_color"),
            secondary=self._palette.get("secondary_accent") or None,
        )
        for key in _GENERATED_KEYS:
            if key in derived:
                self._palette[key] = derived[key]

    def _refresh_all(self) -> None:
        pal = self._palette
        self._primary = pal.get("accent_color", self._primary)
        self._primary_btn.setText(self._primary)
        self._primary_btn.setStyleSheet(_swatch_style(self._primary))
        sec = pal.get("secondary_accent") or self._primary
        self._secondary_btn.setText(sec if pal.get("secondary_accent") else "none")
        self._secondary_btn.setStyleSheet(_swatch_style(sec))
        for field, btn in self._colour_buttons.items():
            value = pal.get(field, "#000000")
            shown = value if str(value).startswith("#") else "#%02x%02x%02x" % parse_color(value)
            btn.setText(shown)
            btn.setStyleSheet(_swatch_style(shown))
        self._busy = True
        try:
            self._style_combo.setCurrentIndex(scheme.STYLE_KEYS.index(self._style))
            for key, b in self._mode_buttons.items():
                b.setChecked(key == self._mode)
            for key, label, cand in scheme.variants(self._primary, self._style, self._mode):
                self._cards[key].set_palette(cand)
            for key, card in self._cards.items():
                card.setChecked(self._has_scheme and key == self._harmony and not self._secondary_manual)
        finally:
            self._busy = False
        self._preview.set_palette(pal)

    # ── control handlers ──

    def _on_harmony(self, key: str) -> None:
        self._harmony = key
        self._secondary_manual = None
        self._secondary_auto.blockSignals(True)
        self._secondary_auto.setChecked(True)
        self._secondary_auto.blockSignals(False)
        self._generate()

    def _on_style(self, index: int) -> None:
        self._style = self._style_combo.itemData(index) or "picked"
        self._generate()

    def _on_mode(self, key: str) -> None:
        self._mode = key
        self._generate()

    def _on_surprise(self) -> None:
        self._primary = scheme.random_primary()
        self._generate()

    def _on_secondary_auto(self, on: bool) -> None:
        if on:
            self._secondary_manual = None
            self._generate()
        else:
            self._secondary_manual = self._palette.get("secondary_accent") or self._primary

    def _pick_primary(self) -> None:
        color = QColorDialog.getColor(QColor(self._primary), self, "Primary colour")
        if color.isValid():
            self._primary = color.name()
            self._generate()

    def _pick_secondary(self) -> None:
        current = self._palette.get("secondary_accent") or self._primary
        color = QColorDialog.getColor(QColor(current), self, "Secondary colour")
        if color.isValid():
            self._secondary_manual = color.name()
            self._secondary_auto.blockSignals(True)
            self._secondary_auto.setChecked(False)
            self._secondary_auto.blockSignals(False)
            self._generate()

    def _pick_colour(self, field: str) -> None:
        current = self._palette.get(field, "#000000")
        shown = current if str(current).startswith("#") else "#%02x%02x%02x" % parse_color(current)
        color = QColorDialog.getColor(QColor(shown), self, "Choose colour")
        if not color.isValid():
            return
        self._palette[field] = color.name()
        if self._auto and field in ("background_color", "text_color"):
            self._rederive()
        self._has_scheme = False
        self._refresh_all()

    def _on_fine_toggled(self, on: bool) -> None:
        self._fine.setVisible(on)
        self._fine_toggle.setText("Fine-tune colours ▾" if on else "Fine-tune colours ▸")
        self.adjustSize()

    def _sync_auto_state(self) -> None:
        for field in ("secondary_background", "border_color", "hover_bg"):
            self._colour_buttons[field].setEnabled(not self._auto)

    def _on_auto_toggled(self, on: bool) -> None:
        self._auto = bool(on)
        self._sync_auto_state()
        if on:
            self._rederive()
            self._refresh_all()

    def _apply_duplicate(self, _index: int = 0) -> None:
        key = self._dup_combo.currentData()
        if not key:
            return
        source = {**DEFAULT_PRESETS, **self._existing}.get(key)
        if not source:
            return
        name = self._palette.get("name", "")
        self._palette = dict(source)
        self._palette["name"] = name
        self._primary = self._palette.get("accent_color", self._primary)
        self._mode = "dark" if is_dark(parse_color(self._palette.get("background_color", "#1e1e1e"))) else "light"
        self._secondary_manual = self._palette.get("secondary_accent")
        self._secondary_auto.blockSignals(True)
        self._secondary_auto.setChecked(self._secondary_manual is None)
        self._secondary_auto.blockSignals(False)
        self._has_scheme = False
        self._refresh_all()

    def _on_accept(self) -> None:
        if not self._name_edit.text().strip():
            self._name_edit.setFocus()
            return
        self.accept()

    # ── Public API ──

    def result_preset(self) -> Tuple[str, Dict[str, str]]:
        """Return (name, palette_dict) after the dialog was accepted."""
        name = self._name_edit.text().strip()
        palette = dict(self._palette)
        palette["name"] = name
        palette["auto"] = "1" if self._auto else "0"
        if self._has_scheme:
            palette["scheme"] = f"{self._harmony}|{self._style}|{self._mode}"
        else:
            palette.pop("scheme", None)
        # Anything still missing (a preset made by hand) is filled in from the background and
        # accent, so every preset is complete.
        derived = derive_palette(palette.get("background_color", "#1e1e1e"),
                                 accent=palette.get("accent_color"), text=palette.get("text_color"),
                                 secondary=palette.get("secondary_accent") or None)
        for key, value in derived.items():
            if key != "name" and not palette.get(key):
                palette[key] = value
        if not self._auto and not str(palette.get("hover_bg", "")).startswith("rgba"):
            palette["hover_bg"] = derived["hover_bg"]
        return name, palette
