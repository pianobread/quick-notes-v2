"""Compact formatting toolbar for the note editor."""
from __future__ import annotations

from PySide6.QtGui import QFont, QTextListFormat
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QInputDialog,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
)

from ui import icons, message_box
from ui.editor import NoteEditor


class EditorToolbar(QToolBar):
    def __init__(self, editor: NoteEditor, parent=None):
        super().__init__(parent)
        self._editor = editor
        self.setMovable(False)
        self.setFloatable(False)

        self._icon_buttons = []       # (button, icon name): drawn from resources/icons when present
        self._btn_bold = self._add_action("B", "Bold (Ctrl+B)", editor.toggle_bold, checkable=True, icon="bold")
        self._btn_italic = self._add_action("I", "Italic (Ctrl+I)", editor.toggle_italic, checkable=True, icon="italic")
        self._btn_underline = self._add_action("U", "Underline (Ctrl+U)", editor.toggle_underline, checkable=True, icon="underline")
        self._btn_strike = self._add_action("S", "Strikethrough (Ctrl+Shift+X)", editor.toggle_strikethrough, checkable=True, icon="strike")
        self.addSeparator()

        self._heading_box = QComboBox()
        self._heading_box.addItems(["Normal", "Heading 1", "Heading 2", "Heading 3"])
        self._heading_box.currentIndexChanged.connect(editor.set_heading)
        self.addWidget(self._heading_box)
        self.addSeparator()

        self._btn_bullet = self._add_action("\u2022", "Bulleted list (Ctrl+Shift+L)", editor.toggle_bullet_list, checkable=True, icon="bullet")
        self._btn_numbered = self._add_action("1.", "Numbered list (Ctrl+Shift+O)", editor.toggle_numbered_list, checkable=True, icon="numbered")
        self._btn_checkbox = self._add_action("\u2611", "Checkbox (Ctrl+Shift+C)", editor.insert_checkbox, icon="checkbox")
        self.addSeparator()

        self._btn_code = self._add_action("</>", "Code (Ctrl+` or Ctrl+Shift+M)", editor.toggle_code_format, checkable=True, icon="code")
        self._btn_size_up = self._add_action("A+", "Increase size (Ctrl+=)", lambda: editor.increase_font_size(), icon="size-up")
        self._btn_size_down = self._add_action("A-", "Decrease size (Ctrl+-)", lambda: editor.decrease_font_size(), icon="size-down")
        self._btn_font = self._add_action("Aa", "Cycle font (Ctrl+Shift+F)", editor.cycle_font_family, icon="font")
        self.addSeparator()

        self._add_action("🔗", "Insert link", self._prompt_link, icon="link")
        self._add_equation_button()
        self._insert_menu = self._add_insert_menu()
        self.add_insert_entry("Image...", self._prompt_image)
        self.add_insert_entry("Chemistry diagram", self._editor.new_chemistry)

        self._editor.cursorPositionChanged.connect(self.update_format_states)
        self._editor.currentCharFormatChanged.connect(lambda _: self.update_format_states())
        self.update_format_states()

    def _add_action(self, label: str, tooltip: str, callback, checkable: bool = False,
                    icon: str = "") -> QToolButton:
        button = QToolButton()
        button.setText(label)
        button.setToolTip(tooltip)
        button.setCheckable(checkable)
        button.clicked.connect(callback)
        self.addWidget(button)
        if icon:
            self._icon_buttons.append((button, icon))
        return button

    def _add_insert_menu(self) -> QMenu:
        """One button for everything that is put into a note from outside it (pictures, and the
        editors that open in a window of their own). A new kind of content adds a line with
        :meth:`add_insert_entry`; the toolbar itself stays the same size."""
        button = QToolButton()
        button.setText("Insert")
        button.setToolTip("Insert image, chemistry diagram...")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # The drop-down arrow is drawn in the button's padding, to the right of the text, not over it.
        button.setStyleSheet(
            "QToolButton { padding: 2px 18px 2px 6px; }"
            "QToolButton::menu-indicator { subcontrol-origin: padding; subcontrol-position: center right; right: 5px; }"
        )
        menu = QMenu(button)
        button.setMenu(menu)
        self.addWidget(button)
        self._insert_button = button
        self._icon_buttons.append((button, "insert"))
        return menu

    def add_insert_entry(self, label: str, callback) -> None:
        self._insert_menu.addAction(label).triggered.connect(lambda _=False: callback())

    def apply_icons(self, color: str) -> None:
        """Use the drawn SVG icons (``resources/icons``) tinted with ``color``; a button whose
        file does not exist keeps its text."""
        for button, name in self._icon_buttons:
            if button.property("qnIconName"):
                icons.retint(button, color)
            else:
                icons.set_icon(button, name, color)

    def _add_equation_button(self) -> QToolButton:
        """One button for the equation editor; Visual / LaTeX is switched inside it."""
        button = QToolButton()
        button.setText("∑")
        button.setToolTip("Insert equation (Ctrl+Shift+E)")
        button.clicked.connect(self._editor.new_equation)
        self.addWidget(button)
        self._icon_buttons.append((button, "equation"))
        return button

    def update_format_states(self) -> None:
        cursor = self._editor.textCursor()
        char_fmt = cursor.charFormat()

        self._btn_bold.blockSignals(True)
        self._btn_italic.blockSignals(True)
        self._btn_underline.blockSignals(True)
        self._btn_strike.blockSignals(True)
        self._btn_code.blockSignals(True)
        self._btn_bullet.blockSignals(True)
        self._btn_numbered.blockSignals(True)
        self._heading_box.blockSignals(True)

        is_bold = char_fmt.fontWeight() > QFont.Weight.Normal
        self._btn_bold.setChecked(is_bold)
        self._btn_italic.setChecked(char_fmt.fontItalic())
        self._btn_underline.setChecked(char_fmt.fontUnderline())
        self._btn_strike.setChecked(char_fmt.fontStrikeOut())

        families = char_fmt.fontFamilies()
        is_code = bool(families) and families[0] == "Consolas"
        self._btn_code.setChecked(is_code)

        current_list = cursor.currentList()
        is_bullet = False
        is_numbered = False
        if current_list is not None:
            style = current_list.format().style()
            is_bullet = (style == QTextListFormat.Style.ListDisc)
            is_numbered = (style == QTextListFormat.Style.ListDecimal)
        self._btn_bullet.setChecked(is_bullet)
        self._btn_numbered.setChecked(is_numbered)

        size = char_fmt.fontPointSize()
        if size == 20:
            self._heading_box.setCurrentIndex(1)
        elif size == 16:
            self._heading_box.setCurrentIndex(2)
        elif size == 14:
            self._heading_box.setCurrentIndex(3)
        else:
            self._heading_box.setCurrentIndex(0)

        self._btn_bold.blockSignals(False)
        self._btn_italic.blockSignals(False)
        self._btn_underline.blockSignals(False)
        self._btn_strike.blockSignals(False)
        self._btn_code.blockSignals(False)
        self._btn_bullet.blockSignals(False)
        self._btn_numbered.blockSignals(False)
        self._heading_box.blockSignals(False)

    def _prompt_link(self) -> None:
        url, ok = QInputDialog.getText(self, "Insert Link", "URL:")
        if ok and url.strip():
            self._editor.insert_link(url.strip())

    def _prompt_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Insert Image",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp)",
        )
        if path and not self._editor.insert_image_from_file(path):
            message_box.warning(self, "Insert Image", "Couldn't read that file as an image.")
