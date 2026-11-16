"""The Settings window: a themed, non-modal window with a category list on the left and a
page on the right.

* Every change is applied to the note window straight away (``settings_changed`` carries
  only the keys that changed, after a short pause), so opacity, fonts and colours can be
  judged live. There is no OK / Cancel: **Revert** restores what was set when the window
  opened, and each page has **Reset page**.
* The pages are generated from ``app/settings_schema.py``; the theme tiles, the custom
  theme list and the data page are the only hand-built parts.
* The window never holds the whole ``Settings`` object back to the application, so it
  cannot overwrite things changed meanwhile (window position, equation window size ...).
"""
from __future__ import annotations

import dataclasses
import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFontComboBox, QFormLayout,
    QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from app.settings import DEFAULT_PRESETS, RESERVED_PRESET_KEYS, Settings, resolve_theme, resolve_theme_palette
from app.settings_schema import CATEGORIES, Field, fields_for, shortcut_conflicts
from ui import message_box
from ui.custom_preset_dialog import CustomPresetDialog
from ui.dialog_lifetime import run_modal
from ui.appearance import Appearance, appearance_manager
from ui.theme import detect_dark_system
from ui.themed_dialog import ThemedDialog
from utils import win_backdrop

BUILTIN_THEMES = ("system", "light", "dark", "sepia", "nord")


class _Row:
    """One setting row: its label, its control, and the text the search matches."""

    def __init__(self, field: Optional[Field], label: QWidget, control: QWidget, text: str, getter, setter):
        self.field = field
        self.label = label
        self.control = control
        self.text = text.lower()
        self.get = getter
        self.set = setter

    def set_visible(self, visible: bool) -> None:
        self.label.setVisible(visible)
        self.control.setVisible(visible)


class _ThemeTile(QToolButton):
    """A small preview of one theme; checkable, one at a time."""

    def __init__(self, key: str, caption: str, palette: Dict[str, str]):
        super().__init__()
        self.key = key
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setText(caption)
        self.setIconSize(QSize(64, 40))
        self.setFixedSize(94, 74)
        self.setIcon(QIcon(self._paint(palette)))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(caption)

    @staticmethod
    def _paint(palette: Dict[str, str]) -> QPixmap:
        """A tiny note window in the theme's colours: list pane, text lines, accent button and,
        when the theme has one, the secondary accent as a dot."""
        pm = QPixmap(64, 40)
        pm.fill(QColor(palette.get("background_color", "#1e1e1e")))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.fillRect(0, 0, 18, 40, QColor(palette.get("secondary_background", "#2d2d2d")))
        text = QColor(palette.get("text_color", "#f0f0f0"))
        p.setBrush(text)
        for y, w in ((8, 9), (15, 7), (22, 8)):
            p.drawRoundedRect(4, y, w, 3, 1.5, 1.5)
        p.drawRoundedRect(24, 8, 28, 5, 2, 2)
        p.drawRoundedRect(24, 17, 34, 4, 2, 2)
        p.setBrush(QColor(palette.get("accent_color", "#4c9ffe")))
        p.drawRoundedRect(24, 28, 22, 7, 3.5, 3.5)
        second = palette.get("secondary_accent")
        if second:
            p.setBrush(QColor(second))
            p.drawEllipse(50, 28, 7, 7)
        p.setPen(QColor(palette.get("border_color", "#3e3e3e")))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(0, 0, 63, 39)
        p.end()
        return pm


class _NewThemeTile(QToolButton):
    """The "+" tile at the end of the theme row: opens the theme creator."""

    def __init__(self):
        super().__init__()
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setText("New")
        self.setIconSize(QSize(64, 40))
        self.setFixedSize(94, 74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Create a theme from a colour: complementary, pastel and more")
        self.setAccessibleName("Create a new theme")
        pm = QPixmap(64, 40)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(138, 138, 138, 210))
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidthF(1.4)
        p.setPen(pen)
        p.drawRoundedRect(1, 1, 62, 38, 6, 6)
        pen.setStyle(Qt.PenStyle.SolidLine)
        pen.setWidthF(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(32, 12, 32, 28)
        p.drawLine(24, 20, 40, 20)
        p.end()
        self.setIcon(QIcon(pm))


class SettingsWindow(ThemedDialog):
    #: ``{setting key: new value}`` of what changed, after a short pause.
    settings_changed = Signal(dict)
    data_requested = Signal()
    training_requested = Signal()

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent, title="Settings")
        self.setModal(False)
        self.setMinimumSize(560, 380)
        self.resize(740, 540)

        self._original = settings
        self._current = settings
        self._pending: Dict[str, Any] = {}
        self._rows: List[_Row] = []
        self._rows_by_key: Dict[str, _Row] = {}
        self._pages: Dict[str, Tuple[int, List[_Row]]] = {}
        self._loading = False
        self._tiles: Dict[str, _ThemeTile] = {}
        self._custom_presets: Dict[str, Dict[str, str]] = dict(settings.custom_presets)

        self._emit_timer = QTimer(self)
        self._emit_timer.setSingleShot(True)
        self._emit_timer.setInterval(250)
        self._emit_timer.timeout.connect(self._flush)

        body = self.body_layout()

        # ---- top: search
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search settings...")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._on_search)
        body.addWidget(self._search)

        # ---- middle: categories | pages
        middle = QHBoxLayout()
        middle.setSpacing(10)
        self._categories = QListWidget()
        self._categories.setFixedWidth(150)
        self._categories.setFrameShape(QFrame.Shape.NoFrame)
        self._categories.currentRowChanged.connect(self._on_category)
        middle.addWidget(self._categories)
        self._stack = QStackedWidget()
        middle.addWidget(self._stack, 1)
        body.addLayout(middle, 1)

        for category in CATEGORIES:
            page = self._build_page(category)
            index = self._stack.addWidget(page)
            self._pages[category] = (index, self._page_rows(category))
            self._categories.addItem(QListWidgetItem(category))

        # ---- bottom: revert / reset page / status
        bottom = QHBoxLayout()
        self._status = QLabel("")
        self._status.setWordWrap(True)
        bottom.addWidget(self._status, 1)
        self._reset_btn = QPushButton("Reset page")
        self._reset_btn.setToolTip("Put the settings on this page back to their defaults")
        self._reset_btn.clicked.connect(self._reset_page)
        bottom.addWidget(self._reset_btn)
        self._revert_btn = QPushButton("Revert all")
        self._revert_btn.setToolTip("Go back to the settings from when this window was opened")
        self._revert_btn.clicked.connect(self._revert)
        bottom.addWidget(self._revert_btn)
        body.addLayout(bottom)

        self._load_all(settings)
        self._categories.setCurrentRow(0)
        self._restyle()

    # ================================================================== building
    def _page_rows(self, category: str) -> List[_Row]:
        keys = {f.key for f in fields_for(category)}
        return [r for r in self._rows if r.field is not None and r.field.key in keys]

    def _build_page(self, category: str) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(4, 0, 12, 8)
        if category == "Appearance":
            outer.addWidget(self._build_theme_section())
        elif category == "Data & backup":
            outer.addWidget(self._build_data_section())
        form: Optional[QFormLayout] = None
        group = None
        for field in fields_for(category):
            if form is None or field.group != group:
                group = field.group
                if group:
                    heading = QLabel(group)
                    heading.setObjectName("settingsGroup")
                    f = heading.font()
                    f.setBold(True)
                    heading.setFont(f)
                    outer.addSpacing(8)
                    outer.addWidget(heading)
                form = QFormLayout()
                form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
                form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
                outer.addLayout(form)
            row = self._make_row(field)
            form.addRow(row.label, row.control)
            self._rows.append(row)
            self._rows_by_key[field.key] = row
        if category == "Editor":
            outer.addWidget(self._build_training_section())
        if category == "Appearance":
            note = QLabel("The window's size and position are remembered automatically.")
            note.setWordWrap(True)
            note.setEnabled(False)
            outer.addSpacing(10)
            outer.addWidget(note)
        outer.addStretch(1)
        scroll.setWidget(content)
        return scroll

    # ---- one row per schema field ------------------------------------------------------
    def _make_row(self, field: Field) -> _Row:
        label = QLabel(field.label)
        if field.description:
            label.setToolTip(field.description)
        kind = field.kind
        if kind == "bool":
            w = QCheckBox(field.description or field.label)
            label.setText("")
            w.toggled.connect(lambda v, k=field.key: self._changed(k, bool(v)))
            return _Row(field, label, w, field.label + " " + field.description,
                        w.isChecked, lambda v, w=w: self._quiet(w.setChecked, bool(v)))
        if kind == "int":
            w = QSpinBox()
            w.setRange(int(field.minimum), int(field.maximum))
            w.setSuffix(field.suffix)
            w.valueChanged.connect(lambda v, k=field.key: self._changed(k, int(v)))
            return self._row(field, label, w, w.value, lambda v, w=w: self._quiet(w.setValue, int(round(v))))
        if kind == "float":
            w = QDoubleSpinBox()
            w.setRange(field.minimum, field.maximum)
            w.setSingleStep(field.step)
            w.setSuffix(field.suffix)
            w.valueChanged.connect(lambda v, k=field.key: self._changed(k, float(v)))
            return self._row(field, label, w, w.value, lambda v, w=w: self._quiet(w.setValue, float(v)))
        if kind == "slider":
            box = QWidget()
            lay = QHBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(int(field.minimum), int(field.maximum))
            value_label = QLabel()
            value_label.setMinimumWidth(48)
            lay.addWidget(slider, 1)
            lay.addWidget(value_label)

            def moved(v: int, f=field, vl=value_label) -> None:
                vl.setText(f"{v}{f.suffix}")
                self._changed(f.key, v / f.scale if f.scale != 1.0 else int(v))

            slider.valueChanged.connect(moved)
            return self._row(field, label, box, lambda s=slider, f=field: s.value() / f.scale,
                             lambda v, s=slider, vl=value_label, f=field: self._set_slider(s, vl, f, v))
        if kind == "choice":
            w = QComboBox()
            for value, caption in field.choices:
                w.addItem(caption, value)
            w.currentIndexChanged.connect(lambda _i, k=field.key, w=w: self._changed(k, w.currentData()))
            return self._row(field, label, w, w.currentData, lambda v, w=w, f=field: self._set_choice(w, f, v))
        if kind == "font":
            w = QFontComboBox()
            w.currentFontChanged.connect(lambda font, k=field.key: self._changed(k, font.family()))
            return self._row(field, label, w, lambda w=w: w.currentFont().family(),
                             lambda v, w=w: self._quiet(w.setCurrentFont, QFont(str(v))))
        if kind == "color":
            return self._make_color_row(field, label)
        if kind == "shortcut":
            return self._make_shortcut_row(field, label)
        raise ValueError(f"unknown setting kind {kind!r}")

    def _row(self, field: Field, label: QWidget, control: QWidget, getter, setter) -> _Row:
        if field.description:
            control.setToolTip(field.description)
        return _Row(field, label, control, field.label + " " + field.description, getter, setter)

    def _set_slider(self, slider: QSlider, value_label: QLabel, f: Field, v) -> None:
        shown = int(round(float(v) * f.scale)) if f.scale != 1.0 else int(round(float(v)))
        self._quiet(slider.setValue, shown)
        value_label.setText(f"{slider.value()}{f.suffix}")

    def _set_choice(self, combo: QComboBox, f: Field, v) -> None:
        index = combo.findData(v)
        if index < 0 and v:
            combo.addItem(f"{v} (not available here)", v)       # keep a saved value we cannot show
            index = combo.findData(v)
        self._quiet(combo.setCurrentIndex, max(0, index))

    def _quiet(self, fn: Callable, *args) -> None:
        was = self._loading
        self._loading = True
        try:
            fn(*args)
        finally:
            self._loading = was

    # ---- colour -----------------------------------------------------------------------
    def _make_color_row(self, field: Field, label: QWidget) -> _Row:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        swatch = QPushButton()
        swatch.setMinimumWidth(150)
        swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        reset = QPushButton("Follow theme")
        reset.setToolTip("Remove the override")
        lay.addWidget(swatch)
        lay.addWidget(reset)
        lay.addStretch(1)
        state = {"value": ""}

        def refresh() -> None:
            value = state["value"]
            shown = value or self._theme_colour(field.key)
            pix = QPixmap(18, 18)
            pix.fill(QColor(shown))
            swatch.setIcon(QIcon(pix))
            swatch.setText(value or f"{shown}  (from theme)")
            reset.setEnabled(bool(value))

        def pick() -> None:
            start = QColor(state["value"] or self._theme_colour(field.key))
            chosen = QColorDialog.getColor(start, self, field.label)
            if chosen.isValid():
                state["value"] = chosen.name()
                refresh()
                self._changed(field.key, state["value"])

        def clear() -> None:
            state["value"] = ""
            refresh()
            self._changed(field.key, "")

        swatch.clicked.connect(pick)
        reset.clicked.connect(clear)

        def setter(v) -> None:
            state["value"] = str(v or "")
            refresh()

        row = self._row(field, label, box, lambda: state["value"], setter)
        row.refresh = refresh          # type: ignore[attr-defined]
        return row

    def _theme_colour(self, key: str) -> str:
        palette = self._palette_now()
        return {"background_color": palette["background_color"], "text_color": palette["text_color"],
                "accent_color": palette["accent_color"],
                "equation_color": palette["text_color"]}.get(key, "#888888")

    def _palette_now(self) -> Dict[str, str]:
        return resolve_theme_palette(self._current.appearance_mode, detect_dark_system(), self._custom_presets)

    # ---- shortcut ----------------------------------------------------------------------
    def _make_shortcut_row(self, field: Field, label: QWidget) -> _Row:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        edit = QKeySequenceEdit()
        edit.setMaximumSequenceLength(1)
        clear = QPushButton("Clear")
        clear.setToolTip("No shortcut")
        clear.setVisible(not field.global_shortcut)
        reset = QPushButton("Reset")
        reset.setToolTip("Default shortcut")
        warn = QLabel("")
        warn.setStyleSheet("color: #e5534b;")
        lay.addWidget(edit)
        lay.addWidget(clear)
        lay.addWidget(reset)
        lay.addWidget(warn, 1)
        default = getattr(Settings(), field.key)
        accepted = {"value": ""}

        def commit() -> None:
            if self._loading:
                return
            value = edit.keySequence().toString()
            if not value and field.global_shortcut:
                warn.setText("A shortcut is required")
                return
            clashes = shortcut_conflicts({**self._shortcut_values(), field.key: value})
            if field.key in clashes:
                other = self._rows_by_key.get(clashes[field.key])
                warn.setText(f"Already used by \"{other.field.label}\"" if other else "Already in use")
                return
            warn.setText("")
            accepted["value"] = value
            self._changed(field.key, value)

        edit.editingFinished.connect(commit)
        clear.clicked.connect(lambda: (edit.clear(), commit()))
        reset.clicked.connect(lambda: (edit.setKeySequence(QKeySequence(default)), commit()))

        def setter(v) -> None:
            self._quiet(edit.setKeySequence, QKeySequence(str(v)) if v else QKeySequence())
            accepted["value"] = str(v or "")
            warn.setText("")

        return self._row(field, label, box, lambda: accepted["value"], setter)

    def _shortcut_values(self) -> Dict[str, str]:
        return {r.field.key: r.get() for r in self._rows if r.field and r.field.kind == "shortcut"}

    # ---- hand-built sections -----------------------------------------------------------
    def _build_theme_section(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("Theme")
        f = heading.font()
        f.setBold(True)
        heading.setFont(f)
        lay.addWidget(heading)
        self._tile_row = QHBoxLayout()
        self._tile_row.setSpacing(6)
        tile_holder = QWidget()
        tile_holder.setLayout(self._tile_row)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setFrameShape(QFrame.Shape.NoFrame)
        scroller.setFixedHeight(100)
        scroller.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroller.setWidget(tile_holder)
        lay.addWidget(scroller)
        self._rebuild_tiles()

        self._preview = QLabel()
        self._preview.setMinimumHeight(64)
        self._preview.setWordWrap(True)
        self._preview.setTextFormat(Qt.TextFormat.RichText)
        self._preview.setMargin(10)
        lay.addWidget(self._preview)

        row = QHBoxLayout()
        row.addWidget(QLabel("Your themes:"))
        self._preset_combo = QComboBox()
        self._preset_combo.setMinimumWidth(90)
        self._preset_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(self._preset_combo)
        for caption, slot in (("Create...", self._add_preset), ("Edit...", self._edit_preset),
                              ("Delete", self._delete_preset), ("Export...", self._export_preset),
                              ("Import...", self._import_preset)):
            b = QPushButton(caption)
            b.clicked.connect(slot)
            row.addWidget(b)
            if caption in ("Edit...", "Delete", "Export..."):
                setattr(self, "_preset_btn_" + caption[:3].lower(), b)
        row.addStretch(1)
        lay.addLayout(row)
        self._refresh_preset_widgets()
        return box

    def _rebuild_tiles(self) -> None:
        while self._tile_row.count():
            item = self._tile_row.takeAt(0)
            old = item.widget()
            if old is not None:
                old.hide()
                old.setParent(None)
                old.deleteLater()
        self._tiles = {}
        dark = detect_dark_system()
        for key in list(BUILTIN_THEMES) + list(self._custom_presets):
            palette = resolve_theme_palette(key, dark, self._custom_presets)
            caption = self._custom_presets[key].get("name", key) if key in self._custom_presets else key.capitalize()
            tile = _ThemeTile(key, caption, palette)
            tile.clicked.connect(lambda _=False, k=key: self._pick_theme(k))
            self._tile_row.addWidget(tile)
            self._tiles[key] = tile
        new_tile = _NewThemeTile()
        new_tile.clicked.connect(self._add_preset)
        self._tile_row.addWidget(new_tile)
        self._tile_row.addStretch(1)
        self._check_tile(self._current.appearance_mode)

    def _check_tile(self, key: str) -> None:
        for k, t in self._tiles.items():
            t.setChecked(k == key)

    def _pick_theme(self, key: str) -> None:
        self._changed("appearance_mode", key)
        self._check_tile(key)

    def _build_data_section(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        text = QLabel("Backups, the Trash, history and off-site copies are managed in the Data window.")
        text.setWordWrap(True)
        lay.addWidget(text)
        button = QPushButton("Open Data, Trash && Backups...")
        button.clicked.connect(self.data_requested)
        lay.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        return box

    def _build_training_section(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        heading = QLabel("Teach the highlights")
        heading.setObjectName("settingsGroup")
        f = heading.font()
        f.setBold(True)
        heading.setFont(f)
        lay.addWidget(heading)
        text = QLabel("Pick some of your notes, let a stronger model suggest highlights, correct them with "
                      "the keyboard, and train the small highlight model on your corrections. A new model "
                      "is only used if it does better than the one you have.")
        text.setWordWrap(True)
        lay.addWidget(text)
        button = QPushButton("Train highlights...")
        button.clicked.connect(self.training_requested)
        lay.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        return box

    # ================================================================== state
    def _load_all(self, settings: Settings) -> None:
        self._loading = True
        self._current = settings
        try:
            self._custom_presets = dict(settings.custom_presets)
            for row in self._rows:
                if row.field is None:
                    continue
                row.set(getattr(settings, row.field.key))
            self._rebuild_tiles()
            self._refresh_preset_widgets()
            self._refresh_colour_rows()
            self._update_preview()
        finally:
            self._loading = False

    def apply_external(self, changes: Dict[str, Any]) -> None:
        """Settings changed (and were saved) somewhere else, e.g. by a shortcut: show them here
        without sending them back as if the user had typed them."""
        valid = {k: v for k, v in changes.items() if hasattr(self._current, k)}
        if not valid:
            return
        self._current = dataclasses.replace(self._current, **valid)
        for key in valid:
            self._pending.pop(key, None)
            row = self._rows_by_key.get(key)
            if row is not None:
                row.set(valid[key])
        self._update_preview()

    def _refresh_colour_rows(self) -> None:
        for row in self._rows:
            refresh = getattr(row, "refresh", None)
            if refresh is not None:
                refresh()

    def _changed(self, key: str, value: Any) -> None:
        if self._loading:
            return
        if getattr(self._current, key) == value:
            return
        self._current = dataclasses.replace(self._current, **{key: value})
        self._pending[key] = value
        if key in ("appearance_mode", "background_color", "text_color", "accent_color", "custom_presets"):
            self._refresh_colour_rows()
        self._update_preview()
        self._restyle()
        self._emit_timer.start()

    def _flush(self) -> None:
        if not self._pending:
            return
        changes, self._pending = self._pending, {}
        # The application clamps; echo what it will keep so the controls match.
        self.settings_changed.emit(changes)
        self._status.setText("Applied")
        QTimer.singleShot(1500, lambda: self._status.setText("") if not self._pending else None)

    def current_settings(self) -> Settings:
        """The settings as edited (clamped)."""
        return self._current.clamped()

    # kept for callers written against the old modal dialog
    result_settings = current_settings

    def _revert(self) -> None:
        changes = {}
        for f in dataclasses.fields(Settings):
            if getattr(self._current, f.name) != getattr(self._original, f.name):
                changes[f.name] = getattr(self._original, f.name)
        self._current = self._original
        self._load_all(self._original)
        self._pending.update(changes)
        self._restyle()
        self._flush()
        self._status.setText("Reverted")

    def _reset_page(self) -> None:
        row = self._categories.currentRow()
        if row < 0:
            return
        category = CATEGORIES[row]
        defaults = Settings()
        for field in fields_for(category):
            self._rows_by_key[field.key].set(getattr(defaults, field.key))
            self._changed(field.key, getattr(defaults, field.key))
        if category == "Appearance":
            self._pick_theme(defaults.appearance_mode)
            self._changed("custom_presets", dict(self._custom_presets))   # themes are kept
        self._refresh_colour_rows()

    # ================================================================== search / navigation
    def _on_category(self, row: int) -> None:
        if 0 <= row < len(CATEGORIES):
            self._stack.setCurrentIndex(self._pages[CATEGORIES[row]][0])
            self._reset_btn.setEnabled(CATEGORIES[row] not in ("Data & backup",))

    def _on_search(self, text: str) -> None:
        query = text.strip().lower()
        first_hit: Optional[int] = None
        for i, category in enumerate(CATEGORIES):
            hits = 0
            for row in self._pages[category][1]:
                visible = not query or query in row.text
                row.set_visible(visible)
                hits += 1 if visible else 0
            item = self._categories.item(i)
            matches = hits > 0 or not query or query in category.lower()
            item.setHidden(not matches)
            if query and matches and first_hit is None:
                first_hit = i
        if first_hit is not None and self._categories.item(self._categories.currentRow()).isHidden():
            self._categories.setCurrentRow(first_hit)

    # ================================================================== appearance preview / style
    def _resolved_theme(self) -> Dict[str, str]:
        return resolve_theme(self._current, detect_dark_system())

    def _update_preview(self) -> None:
        if not hasattr(self, "_preview"):
            return
        t = self._resolved_theme()
        self._preview.setStyleSheet(
            f"background: {t['background_color']}; color: {t['text_color']};"
            f" border: 1px solid {t['border_color']}; border-radius: {max(0, self._current.corner_radius // 2)}px;")
        self._preview.setText(
            f"<span style='font-size:{self._current.text_size}pt'>Preview: the quick brown fox jumps over the "
            f"lazy dog. <span style='color:{t['accent_color']}'>An accent link</span></span>")

    def _restyle(self) -> None:
        """Show the look being edited right away, in this window and every other one
        (they all follow ``appearance_manager()``, see ui/appearance.py)."""
        appearance_manager().set(Appearance.from_settings(self._current))

    # ================================================================== custom themes
    def _refresh_preset_widgets(self) -> None:
        if not hasattr(self, "_preset_combo"):
            return
        self._preset_combo.clear()
        for key, preset in self._custom_presets.items():
            self._preset_combo.addItem(preset.get("name", key), key)
        has = self._preset_combo.count() > 0
        for attr in ("_preset_btn_edi", "_preset_btn_del", "_preset_btn_exp"):
            getattr(self, attr).setEnabled(has)

    def _selected_preset_key(self) -> Optional[str]:
        data = self._preset_combo.currentData()
        return str(data) if data else None

    def _unique_preset_key(self, name: str, exclude: Optional[str] = None) -> str:
        base = name.lower().replace(" ", "_") or "preset"
        taken = set(RESERVED_PRESET_KEYS) | (set(self._custom_presets) - ({exclude} if exclude else set()))
        key, n = base, 2
        while key in taken:
            key, n = f"{base}_{n}", n + 1
        return key

    def _commit_presets(self, select: Optional[str] = None) -> None:
        self._rebuild_tiles()
        self._refresh_preset_widgets()
        if select:
            self._changed("custom_presets", dict(self._custom_presets))
            self._pick_theme(select)
        else:
            self._changed("custom_presets", dict(self._custom_presets))

    def _run_preset_dialog(self, **kwargs) -> Optional[Tuple[str, Dict[str, str]]]:
        dialog = CustomPresetDialog(self, existing_custom_presets=self._custom_presets, **kwargs)
        result: list = []
        run_modal(dialog, lambda dlg: result.append(dlg.result_preset()) if dlg.result() else None)
        return result[0] if result else None

    def _add_preset(self) -> None:
        picked = self._run_preset_dialog()
        if picked:
            name, palette = picked
            key = self._unique_preset_key(name)
            self._custom_presets[key] = palette
            self._commit_presets(select=key)

    def _edit_preset(self) -> None:
        key = self._selected_preset_key()
        if not key or key not in self._custom_presets:
            return
        palette = self._custom_presets[key]
        picked = self._run_preset_dialog(preset_name=palette.get("name", key), palette=palette)
        if picked:
            name, new_palette = picked
            new_key = self._unique_preset_key(name, exclude=key)
            was_selected = self._current.appearance_mode == key
            del self._custom_presets[key]
            self._custom_presets[new_key] = new_palette
            self._commit_presets()
            if was_selected:
                self._pick_theme(new_key)

    def _delete_preset(self) -> None:
        key = self._selected_preset_key()
        if not key or key not in self._custom_presets:
            return
        if self._current.appearance_mode == key:
            self._pick_theme("system")
        del self._custom_presets[key]
        self._commit_presets()

    def _export_preset(self) -> None:
        key = self._selected_preset_key()
        if not key:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export theme", f"{key}.json", "Theme (*.json)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(self._custom_presets[key], fh, indent=2)
            except OSError as exc:
                message_box.warning(self, "Quick Notes", f"Could not save the theme: {exc}")

    def _import_preset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import theme", "", "Theme (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("not a theme file")
            palette = {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float))}
            for required in ("background_color", "text_color", "accent_color"):
                if not QColor(palette.get(required, "")).isValid():
                    raise ValueError(f"missing or invalid {required}")
        except (OSError, ValueError) as exc:
            message_box.warning(self, "Quick Notes", f"Could not read that theme: {exc}")
            return
        name = palette.get("name") or "Imported"
        palette = {**DEFAULT_PRESETS["dark"], **palette, "name": name}     # fill any missing colour
        key = self._unique_preset_key(name)
        self._custom_presets[key] = palette
        self._commit_presets(select=key)
