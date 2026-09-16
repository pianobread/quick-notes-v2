"""Settings dialog: minimal controls for the handful of things Quick
Notes lets the user customize (spec section 7)."""
from __future__ import annotations

import dataclasses
from typing import Dict, Optional

from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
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
from ui.custom_preset_dialog import CustomPresetDialog
from ui.theme import build_stylesheet, detect_dark_system


class SettingsWindow(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Quick Notes Settings")
        self.setMinimumWidth(460)
        # This dialog has grown a lot of rows (equation/move-shortcut/
        # preset controls on top of the original settings) - tall enough
        # that on a lot of screens it used to render partly off-screen
        # with no way to reach the OK button. Cap it to a sane fraction of
        # the available screen and let the content scroll instead.
        screen = QApplication.primaryScreen()
        max_height = 640
        if screen is not None:
            max_height = max(420, int(screen.availableGeometry().height() * 0.85))
        self.resize(460, min(640, max_height))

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
        form.addRow("Equation font size:", self._equation_font_size)

        self._equation_color_button = self._make_color_button(
            "equation", "Equation color override", settings.equation_color or "#f0f0f0"
        )
        form.addRow("Equation color:", self._equation_color_button)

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
        self._appearance.currentTextChanged.connect(self._on_appearance_changed)
        # Initialise button states + theme this dialog to match the
        # current selection (it's its own top-level window, so it needs
        # this explicitly - see ui/theme.py).
        self._on_appearance_changed(self._appearance.currentText())

        # ── OK / Cancel (pinned outside the scroll area - always reachable,
        # even if the rest of the content needs to scroll) ─────────────────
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

    # ── Theming (this dialog is its own top-level window - see ui/theme.py) ────

    def _apply_live_theme(self) -> None:
        """Restyle this dialog to match whatever appearance/colour choices
        are currently selected, so it previews the theme live instead of
        only updating after OK is clicked (and never sitting there
        unthemed/default-grey while you decide)."""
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
        """QKeySequenceEdit captures every keypress (including Delete/
        Backspace) as part of the shortcut, so there's no way to type your
        way to an empty value - a real clear button is needed instead."""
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

    def _on_appearance_changed(self, mode: str) -> None:
        """Update colour button labels to match the selected preset."""
        is_system = mode == "system"
        # In system mode, overrides aren't meaningful; grey them out
        self._background_button.setEnabled(not is_system)
        self._text_color_button.setEnabled(not is_system)
        self._accent_button.setEnabled(True)  # accent override always allowed
        self._clear_overrides_btn.setEnabled(True)

        # Show what colours the preset would produce
        all_custom = self._custom_presets
        palette = resolve_theme_palette(mode, True, all_custom)
        self._background_button.setText(
            self._background_color or palette["background_color"]
        )
        self._text_color_button.setText(
            self._text_color or palette["text_color"]
        )
        self._accent_button.setText(
            self._accent_color or palette["accent_color"]
        )
        self._equation_color_button.setText(
            self._equation_color or palette["text_color"]
        )
        self._apply_live_theme()

    # ── Colour override helpers ───────────────────────────────────────────────

    def _make_color_button(self, kind: str, title: str, initial_hex: str) -> QPushButton:
        button = QPushButton(initial_hex)

        def pick_color() -> None:
            current = {
                "background": self._background_color or initial_hex,
                "text": self._text_color or initial_hex,
                "accent": self._accent_color or initial_hex,
                "equation": self._equation_color or initial_hex,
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
        """Turn a preset name into a dict key that can never collide with a
        built-in preset name (a custom preset named e.g. "Dark" used to
        silently shadow the real Dark preset - see resolve_theme_palette)
        or with another custom preset."""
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
                # The rename changed the dict key out from under the
                # currently-selected preset - without this, the combo
                # can't find "key" anymore and silently falls back to
                # "system", quietly discarding the user's selection.
                self._appearance.setCurrentText(new_key)
            self._on_appearance_changed(self._appearance.currentText())

    def _delete_preset(self) -> None:
        row = self._preset_list.currentRow()
        if row < 0:
            return
        key = list(self._custom_presets.keys())[row]
        # If the deleted preset is the current mode, fall back to system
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
            corner_radius=self._corner_radius.value(),
            appearance_mode=self._appearance.currentText(),
            background_style=self._bg_style.currentText(),
            custom_presets=self._custom_presets,
        ).clamped()
