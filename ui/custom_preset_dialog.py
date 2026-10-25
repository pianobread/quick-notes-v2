"""Dialog for creating or editing a custom appearance preset."""
from __future__ import annotations

from typing import Dict, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from app.palette import derive_palette, derived_keys
from app.settings import DEFAULT_PRESETS
from ui.themed_dialog import ThemedDialog


_COLOUR_FIELDS: list[tuple[str, str]] = [
    ("background_color",      "Background"),
    ("text_color",            "Text"),
    ("secondary_background",  "Secondary background"),
    ("border_color",          "Border"),
    ("accent_color",          "Accent"),
    ("hover_bg",              "Hover highlight"),
]


class CustomPresetDialog(ThemedDialog):
    """Add or edit a custom colour preset."""

    def __init__(
        self,
        parent=None,
        preset_name: str = "",
        palette: Optional[Dict[str, str]] = None,
        existing_custom_presets: Optional[Dict[str, Dict[str, str]]] = None,
    ):
        super().__init__(parent, title="Custom Preset" if not preset_name else f"Edit '{preset_name}'")
        self.setMinimumWidth(360)

        self._palette: Dict[str, str] = dict(palette or DEFAULT_PRESETS["dark"])
        self._existing = existing_custom_presets or {}
        # A new preset starts in "generate" mode: pick a background and an accent and the
        # panel, border, hover and selection colours are worked out to match (app/palette.py).
        self._auto = (not preset_name) or self._palette.get("auto") == "1"

        outer = self.body_layout()

        # ── "Duplicate from" row ──────────────────────────────────────────
        dup_row = QHBoxLayout()
        dup_row.addWidget(QLabel("Start from:"))
        self._dup_combo = QComboBox()
        all_sources = {**DEFAULT_PRESETS, **self._existing}
        for key, p in all_sources.items():
            self._dup_combo.addItem(p.get("name", key), key)
        self._dup_combo.setCurrentIndex(-1)
        self._dup_btn = QPushButton("Copy")
        self._dup_btn.clicked.connect(self._apply_duplicate)
        dup_row.addWidget(self._dup_combo, 1)
        dup_row.addWidget(self._dup_btn)
        outer.addLayout(dup_row)

        # ── Form ─────────────────────────────────────────────────────────
        form = QFormLayout()
        outer.addLayout(form)

        self._name_edit = QLineEdit(preset_name)
        form.addRow("Preset name:", self._name_edit)

        # Colour buttons
        self._colour_buttons: Dict[str, QPushButton] = {}
        for field, label in _COLOUR_FIELDS:
            btn = self._make_colour_button(field)
            form.addRow(f"{label}:", btn)
            self._colour_buttons[field] = btn

        self._auto_check = QCheckBox("Generate panel, border and hover colours from the background and accent")
        self._auto_check.setChecked(self._auto)
        self._auto_check.toggled.connect(self._on_auto_toggled)
        outer.addWidget(self._auto_check)
        self._sync_auto_state()

        # ── Live preview strip ────────────────────────────────────────────
        self._preview = QFrame()
        self._preview.setFixedHeight(32)
        self._preview.setFrameStyle(QFrame.Shape.StyledPanel)
        outer.addWidget(QLabel("Preview:"))
        outer.addWidget(self._preview)
        self._update_preview()

        # ── Buttons ───────────────────────────────────────────────────────
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _make_colour_button(self, field: str) -> QPushButton:
        btn = QPushButton(self._palette.get(field, "#000000"))
        btn.setFlat(False)
        self._apply_button_style(btn, self._palette.get(field, "#000000"))
        btn.clicked.connect(lambda checked=False, f=field: self._pick_colour(f))
        return btn

    def _pick_colour(self, field: str) -> None:
        current = self._palette.get(field, "#000000")
        color = QColorDialog.getColor(QColor(current), self, f"Choose {field}")
        if color.isValid():
            hex_color = color.name()
            self._palette[field] = hex_color
            btn = self._colour_buttons[field]
            btn.setText(hex_color)
            self._apply_button_style(btn, hex_color)
            if self._auto and field in ("background_color", "accent_color", "text_color"):
                self._regenerate()
            self._update_preview()

    @staticmethod
    def _apply_button_style(btn: QPushButton, hex_color: str) -> None:
        """Set a coloured swatch background on a button."""
        try:
            c = QColor(hex_color)
            # choose contrast text colour
            luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            text = "#000000" if luma > 128 else "#ffffff"
            btn.setStyleSheet(
                f"background-color: {hex_color}; color: {text}; border-radius: 4px; padding: 2px 6px;"
            )
        except Exception:
            pass

    def _regenerate(self) -> None:
        """Work out the dependent colours (and fix an unreadable text colour) from the
        background, accent and text now chosen."""
        derived = derive_palette(
            self._palette.get("background_color", "#1e1e1e"),
            accent=self._palette.get("accent_color"),
            text=self._palette.get("text_color"),
        )
        for key in ("text_color", "accent_color") + derived_keys():
            self._palette[key] = derived[key]
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        for field, btn in self._colour_buttons.items():
            val = self._palette.get(field, "#000000")
            btn.setText(val)
            self._apply_button_style(btn, val)

    def _sync_auto_state(self) -> None:
        for field in ("secondary_background", "border_color", "hover_bg"):
            self._colour_buttons[field].setEnabled(not self._auto)

    def _on_auto_toggled(self, on: bool) -> None:
        self._auto = bool(on)
        self._sync_auto_state()
        if on:
            self._regenerate()
            self._update_preview()

    def _apply_duplicate(self) -> None:
        key = self._dup_combo.currentData()
        if not key:
            return
        all_sources = {**DEFAULT_PRESETS, **self._existing}
        source = all_sources.get(key)
        if not source:
            return
        self._palette = dict(source)
        if self._auto:
            self._regenerate()
        self._refresh_buttons()
        self._update_preview()

    def _update_preview(self) -> None:
        bg = self._palette.get("background_color", "#1e1e1e")
        accent = self._palette.get("accent_color", "#4c9ffe")
        text = self._palette.get("text_color", "#f0f0f0")
        self._preview.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            f"stop:0 {bg}, stop:0.7 {bg}, stop:1 {accent}); "
            f"color: {text}; border-radius: 4px;"
        )

    def _on_accept(self) -> None:
        name = self._name_edit.text().strip()
        if not name:
            self._name_edit.setFocus()
            return
        self.accept()

    # ── Public API ────────────────────────────────────────────────────────────

    def result_preset(self) -> Tuple[str, Dict[str, str]]:
        """Return (name, palette_dict) after the dialog was accepted."""
        name = self._name_edit.text().strip()
        palette = dict(self._palette)
        palette["name"] = name
        palette["auto"] = "1" if self._auto else "0"
        # Anything still missing (a preset made by hand) is filled in from the background and
        # accent, so every preset is complete.
        derived = derive_palette(palette.get("background_color", "#1e1e1e"),
                                 accent=palette.get("accent_color"), text=palette.get("text_color"))
        for key, value in derived.items():
            if key != "name" and not palette.get(key):
                palette[key] = value
        if not self._auto and not str(palette.get("hover_bg", "")).startswith("rgba"):
            palette["hover_bg"] = derived["hover_bg"]
        return name, palette
