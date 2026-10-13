"""Settings dialog: minimal controls for the handful of things Quick
Notes lets the user customize (spec section 7)."""
from __future__ import annotations

import dataclasses
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFontComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.settings import (
    RESERVED_PRESET_KEYS,
    Settings,
    resolve_theme,
    resolve_theme_palette,
)
from pdfexport.options import PAPER_LABELS
from ui.custom_preset_dialog import CustomPresetDialog
from ui.theme import build_stylesheet, detect_dark_system


class SettingsWindow(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Quick Notes Settings")
        self.setMinimumSize(440, 300)

        screen = QApplication.primaryScreen()
        max_height = 540
        if screen is not None:
            max_height = min(540, int(screen.availableGeometry().height() * 0.82))
        self.resize(480, max_height)

        self._base_settings = settings
        # Working copy of custom presets so edits are only committed on OK
        self._custom_presets: Dict[str, Dict[str, str]] = dict(settings.custom_presets)

        # Colour override state – empty string means "use preset default"
        self._background_color = settings.background_color
        self._text_color = settings.text_color
        self._accent_color = settings.accent_color
        self._equation_color = settings.equation_color

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        scroll_content = QWidget()
        form = QFormLayout(scroll_content)
        form.setContentsMargins(12, 12, 12, 12)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll_area.setWidget(scroll_content)
        outer_layout.addWidget(scroll_area, 1)

        self._shortcut_new = QKeySequenceEdit(QKeySequence(settings.shortcut_new_note))
        form.addRow("New note shortcut:", self._shortcut_new)

        self._shortcut_prev = QKeySequenceEdit(QKeySequence(settings.shortcut_previous_note))
        form.addRow("Show/hide window shortcut:", self._shortcut_prev)

        self._opacity = QDoubleSpinBox()
        self._opacity.setRange(0.35, 1.0)
        self._opacity.setSingleStep(0.05)
        self._opacity.setValue(settings.window_opacity)
        form.addRow("Window opacity:", self._opacity)

        self._width = QSpinBox()
        self._width.setRange(260, 2000)
        self._width.setValue(settings.window_width)
        form.addRow("Window width:", self._width)

        self._height = QSpinBox()
        self._height.setRange(200, 2000)
        self._height.setValue(settings.window_height)
        form.addRow("Window height:", self._height)

        self._text_size = QSpinBox()
        self._text_size.setRange(8, 48)
        self._text_size.setValue(settings.text_size)
        form.addRow("Text size:", self._text_size)

        self._font = QFontComboBox()
        self._font.setCurrentFont(QFont(settings.editor_font))
        form.addRow("Editor font:", self._font)

        self._corner_radius = QSpinBox()
        self._corner_radius.setRange(0, 40)
        self._corner_radius.setValue(settings.corner_radius)
        form.addRow("Corner radius:", self._corner_radius)

        # ── Appearance preset ─────────────────────────────────────────────
        self._appearance = QComboBox()
        self._rebuild_appearance_combo()
        if settings.appearance_mode in [self._appearance.itemText(i) for i in range(self._appearance.count())]:
            self._appearance.setCurrentText(settings.appearance_mode)
        form.addRow("Appearance:", self._appearance)

        # ── Background style ──────────────────────────────────────────────
        self._bg_style = QComboBox()
        self._bg_style.addItems(["solid", "acrylic", "mica"])
        self._bg_style.setCurrentText(settings.background_style)
        form.addRow("Background style:", self._bg_style)

        # ── Colour overrides ──────────────────────────────────────────────
        self._background_button = self._make_color_button(
            "background", "Background color override", settings.background_color or "#1e1e1e"
        )
        form.addRow("BG override:", self._background_button)

        self._text_color_button = self._make_color_button(
            "text", "Text color override", settings.text_color or "#f0f0f0"
        )
        form.addRow("Text override:", self._text_color_button)

        self._accent_button = self._make_color_button(
            "accent", "Accent color override", settings.accent_color or "#4c9ffe"
        )
        form.addRow("Accent override:", self._accent_button)

        self._clear_overrides_btn = QPushButton("Clear colour overrides")
        self._clear_overrides_btn.setToolTip(
            "Remove all custom colour overrides and use the preset colours"
        )
        self._clear_overrides_btn.clicked.connect(self._clear_overrides)
        form.addRow("", self._clear_overrides_btn)

        # ── Equation appearance ──────────────────────────────────────────────
        self._equation_font_size = QSpinBox()
        self._equation_font_size.setRange(8, 96)
        self._equation_font_size.setValue(settings.equation_font_size)
        self._equation_font_size.setSuffix(" pt")
        self._equation_font_size.setToolTip(
            "Default size of equations, in points like text. Resize an individual "
            "equation with Ctrl+= / Ctrl+- (or right-click it); equations you "
            "haven't resized follow this setting."
        )
        form.addRow("Equation font size:", self._equation_font_size)

        self._equation_color_button = self._make_color_button(
            "equation", "Equation color override", settings.equation_color or "#f0f0f0"
        )
        form.addRow("Equation color:", self._equation_color_button)

        # ── Advanced equation editor (MathLive/WebView2) lifecycle ────────────
        self._advanced_eq_idle_timeout = QSpinBox()
        self._advanced_eq_idle_timeout.setRange(10, 3600)
        self._advanced_eq_idle_timeout.setSuffix(" s")
        self._advanced_eq_idle_timeout.setToolTip(
            "How long the advanced equation editor's WebView2 instance may "
            "sit unused before it's recycled to free resources."
        )
        self._advanced_eq_idle_timeout.setValue(settings.advanced_equation_idle_timeout_seconds)
        form.addRow("Advanced editor idle timeout:", self._advanced_eq_idle_timeout)

        self._advanced_eq_release_timeout = QSpinBox()
        self._advanced_eq_release_timeout.setRange(5, 3600)
        self._advanced_eq_release_timeout.setSuffix(" s")
        self._advanced_eq_release_timeout.setToolTip(
            "How long Quick Notes may sit hidden/inactive before the "
            "advanced equation editor's WebView2 instance is fully released."
        )
        self._advanced_eq_release_timeout.setValue(
            settings.advanced_equation_inactive_release_seconds
        )
        form.addRow("Advanced editor release timeout:", self._advanced_eq_release_timeout)

        # ── PDF export ───────────────────────────────────────────────────────
        self._pdf_paper = QComboBox()
        for key, label in PAPER_LABELS.items():
            self._pdf_paper.addItem(label, key)
        self._pdf_paper.setCurrentIndex(max(0, self._pdf_paper.findData(settings.pdf_paper)))
        form.addRow("PDF paper size:", self._pdf_paper)

        self._pdf_font_size = QDoubleSpinBox()
        self._pdf_font_size.setRange(7.0, 24.0)
        self._pdf_font_size.setSingleStep(0.5)
        self._pdf_font_size.setSuffix(" pt")
        self._pdf_font_size.setValue(settings.pdf_font_size)
        self._pdf_font_size.setToolTip(
            "Size of normal text in exported PDFs. Headings, resized text, "
            "equations and pictures scale along with it."
        )
        form.addRow("PDF text size:", self._pdf_font_size)

        self._pdf_margin = QSpinBox()
        self._pdf_margin.setRange(5, 50)
        self._pdf_margin.setSuffix(" mm")
        self._pdf_margin.setValue(int(round(settings.pdf_margin_mm)))
        form.addRow("PDF page margin:", self._pdf_margin)

        self._pdf_page_numbers = QCheckBox("Show page numbers")
        self._pdf_page_numbers.setChecked(settings.pdf_page_numbers)
        form.addRow("", self._pdf_page_numbers)

        # ── Move-window shortcuts ────────────────────────────────────────────
        move_group = QGroupBox("Move window (while focused)")
        move_layout = QFormLayout(move_group)
        move_hint = QLabel(
            "Reposition the window without a mouse (default: the Windows "
            "key + an arrow). Only works while Quick Notes is focused - "
            "leave a field blank to disable that direction. "
            "\u201cMeta\u201d in a shortcut means the Windows key."
        )
        move_hint.setWordWrap(True)
        move_layout.addRow(move_hint)

        self._shortcut_move_up = self._make_shortcut_edit(settings.shortcut_move_up)
        move_layout.addRow("Move up:", self._wrap_with_clear(self._shortcut_move_up))

        self._shortcut_move_down = self._make_shortcut_edit(settings.shortcut_move_down)
        move_layout.addRow("Move down:", self._wrap_with_clear(self._shortcut_move_down))

        self._shortcut_move_left = self._make_shortcut_edit(settings.shortcut_move_left)
        move_layout.addRow("Move left:", self._wrap_with_clear(self._shortcut_move_left))

        self._shortcut_move_right = self._make_shortcut_edit(settings.shortcut_move_right)
        move_layout.addRow("Move right:", self._wrap_with_clear(self._shortcut_move_right))

        self._move_step = QSpinBox()
        self._move_step.setRange(5, 500)
        self._move_step.setSuffix(" px")
        self._move_step.setValue(settings.window_move_step)
        move_layout.addRow("Move step:", self._move_step)

        form.addRow(move_group)

        # ── Custom preset management ──────────────────────────────────────
        preset_group = QGroupBox("Custom presets")
        preset_layout = QVBoxLayout(preset_group)

        self._preset_list = QListWidget()
        self._preset_list.setFixedHeight(90)
        self._refresh_preset_list()
        preset_layout.addWidget(self._preset_list)

        btn_row = QHBoxLayout()
        self._add_preset_btn = QPushButton("Add")
        self._edit_preset_btn = QPushButton("Edit")
        self._del_preset_btn = QPushButton("Delete")
        self._add_preset_btn.clicked.connect(self._add_preset)
        self._edit_preset_btn.clicked.connect(self._edit_preset)
        self._del_preset_btn.clicked.connect(self._delete_preset)
        self._preset_list.currentRowChanged.connect(self._update_preset_buttons)
        btn_row.addWidget(self._add_preset_btn)
        btn_row.addWidget(self._edit_preset_btn)
        btn_row.addWidget(self._del_preset_btn)
        preset_layout.addLayout(btn_row)
        self._update_preset_buttons(-1)
        form.addRow(preset_group)

        # ── Connections ───────────────────────────────────────────────────
        self._appearance.activated.connect(self._on_appearance_user_selected)
        self._appearance.currentTextChanged.connect(self._on_appearance_changed)
        self._on_appearance_changed(self._appearance.currentText())

        # ── OK / Cancel (pinned outside the scroll area) ───────────────────
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        button_bar = QWidget()
        button_layout = QHBoxLayout(button_bar)
        button_layout.setContentsMargins(12, 8, 12, 12)
        button_layout.addWidget(buttons)
        outer_layout.addWidget(button_bar)

    # ── Theming ───────────────────────────────────────────────────────────────

    def _apply_live_theme(self) -> None:
        """Restyle this dialog to match whatever appearance/colour choices are selected."""
        snapshot = dataclasses.replace(
            self._base_settings,
            appearance_mode=self._appearance.currentText(),
            background_color=self._background_color,
            text_color=self._text_color,
            accent_color=self._accent_color,
            custom_presets=self._custom_presets,
        )
        theme = resolve_theme(snapshot, detect_dark_system())
        self.setStyleSheet(build_stylesheet(theme))

    # ── Shortcut helpers ─────────────────────────────────────────────────────

    def _make_shortcut_edit(self, initial: str) -> QKeySequenceEdit:
        return QKeySequenceEdit(QKeySequence(initial) if initial else QKeySequence())

    def _wrap_with_clear(self, edit: QKeySequenceEdit) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(edit, 1)
        clear_btn = QPushButton("Clear")
        clear_btn.setFixedWidth(50)
        clear_btn.clicked.connect(edit.clear)
        row.addWidget(clear_btn)
        return container

    # ── Appearance combo helpers ──────────────────────────────────────────────

    def _rebuild_appearance_combo(self) -> None:
        current = self._appearance.currentText() if hasattr(self, "_appearance") else ""
        self._appearance.blockSignals(True)
        self._appearance.clear()
        self._appearance.addItems(["system", "light", "dark", "sepia", "nord"])
        for key in self._custom_presets:
            self._appearance.addItem(key)
        if current:
            idx = self._appearance.findText(current)
            self._appearance.setCurrentIndex(max(idx, 0))
        self._appearance.blockSignals(False)

    def _on_appearance_user_selected(self, index: int) -> None:
        # User explicitly switched appearance in the dropdown: reset custom overrides
        self._background_color = ""
        self._text_color = ""
        self._accent_color = ""
        self._equation_color = ""
        self._on_appearance_changed(self._appearance.currentText())

    def _on_appearance_changed(self, mode: str) -> None:
        """Update colour button labels to match the selected preset."""
        is_system = mode == "system"
        self._background_button.setEnabled(not is_system)
        self._text_color_button.setEnabled(not is_system)
        self._accent_button.setEnabled(True)
        self._clear_overrides_btn.setEnabled(True)

        all_custom = self._custom_presets
        palette = resolve_theme_palette(mode, True, all_custom)
        self._background_button.setText(
            self._background_color or f"{palette['background_color']} (preset)"
        )
        self._text_color_button.setText(
            self._text_color or f"{palette['text_color']} (preset)"
        )
        self._accent_button.setText(
            self._accent_color or f"{palette['accent_color']} (preset)"
        )
        self._equation_color_button.setText(
            self._equation_color or f"{palette['text_color']} (preset)"
        )
        self._apply_live_theme()

    # ── Colour override helpers ───────────────────────────────────────────────

    def _make_color_button(self, kind: str, title: str, initial_hex: str) -> QPushButton:
        button = QPushButton(initial_hex)

        def pick_color() -> None:
            palette = resolve_theme_palette(
                self._appearance.currentText(), True, self._custom_presets
            )
            current = {
                "background": self._background_color or palette["background_color"],
                "text": self._text_color or palette["text_color"],
                "accent": self._accent_color or palette["accent_color"],
                "equation": self._equation_color or palette["text_color"],
            }[kind]
            color = QColorDialog.getColor(QColor(current), self, title)
            if color.isValid():
                hex_color = color.name()
                button.setText(hex_color)
                if kind == "background":
                    self._background_color = hex_color
                elif kind == "text":
                    self._text_color = hex_color
                elif kind == "accent":
                    self._accent_color = hex_color
                else:
                    self._equation_color = hex_color
                self._apply_live_theme()

        button.clicked.connect(pick_color)
        return button

    def _clear_overrides(self) -> None:
        """Reset all colour overrides to empty (use preset defaults)."""
        self._background_color = ""
        self._text_color = ""
        self._accent_color = ""
        self._equation_color = ""
        self._on_appearance_changed(self._appearance.currentText())

    # ── Custom preset management ──────────────────────────────────────────────

    def _refresh_preset_list(self) -> None:
        self._preset_list.clear()
        for key, preset in self._custom_presets.items():
            self._preset_list.addItem(preset.get("name", key))

    def _update_preset_buttons(self, row: int) -> None:
        has_selection = row >= 0
        self._edit_preset_btn.setEnabled(has_selection)
        self._del_preset_btn.setEnabled(has_selection)

    def _unique_preset_key(self, name: str, exclude: Optional[str] = None) -> str:
        base = name.lower().replace(" ", "_") or "preset"
        taken = set(RESERVED_PRESET_KEYS) | (
            set(self._custom_presets.keys()) - ({exclude} if exclude else set())
        )
        key = base
        suffix = 2
        while key in taken:
            key = f"{base}_{suffix}"
            suffix += 1
        return key

    def _add_preset(self) -> None:
        dialog = CustomPresetDialog(
            self,
            existing_custom_presets=self._custom_presets,
        )
        dialog.setStyleSheet(self.styleSheet())
        if dialog.exec():
            name, palette = dialog.result_preset()
            key = self._unique_preset_key(name)
            self._custom_presets[key] = palette
            self._refresh_preset_list()
            self._rebuild_appearance_combo()
            self._on_appearance_changed(self._appearance.currentText())

    def _edit_preset(self) -> None:
        row = self._preset_list.currentRow()
        if row < 0:
            return
        key = list(self._custom_presets.keys())[row]
        palette = self._custom_presets[key]
        dialog = CustomPresetDialog(
            self,
            preset_name=palette.get("name", key),
            palette=palette,
            existing_custom_presets=self._custom_presets,
        )
        dialog.setStyleSheet(self.styleSheet())
        if dialog.exec():
            name, new_palette = dialog.result_preset()
            new_key = self._unique_preset_key(name, exclude=key)
            was_selected = self._appearance.currentText() == key
            del self._custom_presets[key]
            self._custom_presets[new_key] = new_palette
            self._refresh_preset_list()
            self._rebuild_appearance_combo()
            if was_selected:
                self._appearance.setCurrentText(new_key)
            self._on_appearance_changed(self._appearance.currentText())

    def _delete_preset(self) -> None:
        row = self._preset_list.currentRow()
        if row < 0:
            return
        key = list(self._custom_presets.keys())[row]
        if self._appearance.currentText() == key:
            self._appearance.setCurrentText("system")
        del self._custom_presets[key]
        self._refresh_preset_list()
        self._rebuild_appearance_combo()
        self._update_preset_buttons(-1)
        self._on_appearance_changed(self._appearance.currentText())

    # ── Result ────────────────────────────────────────────────────────────────

    def result_settings(self) -> Settings:
        new_shortcut_new = (
            self._shortcut_new.keySequence().toString()
            or self._base_settings.shortcut_new_note
        )
        new_shortcut_prev = (
            self._shortcut_prev.keySequence().toString()
            or self._base_settings.shortcut_previous_note
        )
        return Settings(
            shortcut_new_note=new_shortcut_new,
            shortcut_previous_note=new_shortcut_prev,
            shortcut_move_up=self._shortcut_move_up.keySequence().toString(),
            shortcut_move_down=self._shortcut_move_down.keySequence().toString(),
            shortcut_move_left=self._shortcut_move_left.keySequence().toString(),
            shortcut_move_right=self._shortcut_move_right.keySequence().toString(),
            window_move_step=self._move_step.value(),
            window_opacity=self._opacity.value(),
            window_width=self._width.value(),
            window_height=self._height.value(),
            text_size=self._text_size.value(),
            editor_font=self._font.currentFont().family(),
            background_color=self._background_color,
            text_color=self._text_color,
            accent_color=self._accent_color,
            equation_font_size=self._equation_font_size.value(),
            equation_color=self._equation_color,
            advanced_equation_idle_timeout_seconds=self._advanced_eq_idle_timeout.value(),
            advanced_equation_inactive_release_seconds=self._advanced_eq_release_timeout.value(),
            pdf_paper=self._pdf_paper.currentData() or "a4",
            pdf_font_size=self._pdf_font_size.value(),
            pdf_margin_mm=float(self._pdf_margin.value()),
            pdf_page_numbers=self._pdf_page_numbers.isChecked(),
            corner_radius=self._corner_radius.value(),
            appearance_mode=self._appearance.currentText(),
            background_style=self._bg_style.currentText(),
            custom_presets=self._custom_presets,
        ).clamped()
