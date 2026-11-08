"""Compact formatting toolbar for the note editor."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPixmap, QTextListFormat
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFileDialog,
    QInputDialog,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
    QWidget,
)

from ui import icons, message_box
from ui.editor import NoteEditor


class EditorToolbar(QToolBar):
    def __init__(self, editor: NoteEditor, parent=None):
        super().__init__(parent)
        self._editor = editor
        self.setMovable(False)
        self.setFloatable(False)
        # Responsive: when the window is narrow the last groups fold into a "More" menu
        # (see ``_relayout``) instead of every button being squeezed to nothing.
        self._groups = [[]]            # lists of QActions; a separator starts the next list
        self._seps = []                # the separator action *before* groups[i+1]

        self._icon_color = ""
        self._icon_buttons = []       # (button, icon name): drawn from resources/icons when present
        # Breathing room before the first button (QToolBar ignores setContentsMargins for its
        # row, so it is a real item; ``_relayout`` reserves the same amount at the right edge).
        self._lead = QWidget()
        self._lead.setFixedSize(self._EDGE_PAD, 24)
        self._lead_action = self.addWidget(self._lead)
        self._btn_bold = self._add_action("B", "Bold (Ctrl+B)", editor.toggle_bold, checkable=True, icon="bold")
        self._btn_italic = self._add_action("I", "Italic (Ctrl+I)", editor.toggle_italic, checkable=True, icon="italic")
        self._btn_underline = self._add_action("U", "Underline (Ctrl+U)", editor.toggle_underline, checkable=True, icon="underline")
        self._btn_strike = self._add_action("S", "Strikethrough (Ctrl+Shift+X)", editor.toggle_strikethrough, checkable=True, icon="strike")
        self._new_group()

        self._heading_box = QComboBox()
        self._heading_box.setAccessibleName("Text style")
        #self._heading_box.setFixedWidth(86)
        self._heading_box.setFixedHeight(24)
        self._heading_box.setStyleSheet("QComboBox { padding: 1px 6px; min-height: 0px; }")
        self._heading_box.addItems(["Normal", "Heading 1", "Heading 2", "Heading 3"])
        self._heading_box.currentIndexChanged.connect(editor.set_heading)
        self._track(self._heading_box)
        self._new_group()

        self._btn_bullet = self._add_action("\u2022", "Bulleted list (Ctrl+Shift+L)", editor.toggle_bullet_list, checkable=True, icon="bullet")
        self._btn_numbered = self._add_action("1.", "Numbered list (Ctrl+Shift+O)", editor.toggle_numbered_list, checkable=True, icon="numbered")
        self._btn_checkbox = self._add_action("\u2611", "Checkbox (Ctrl+Shift+C)", editor.insert_checkbox, icon="checkbox")
        self._new_group()

        self._btn_code = self._add_action("</>", "Code (Ctrl+` or Ctrl+Shift+M)", editor.toggle_code_format, checkable=True, icon="code")
        self._btn_size_up = self._add_action("A+", "Increase size (Ctrl+=)", lambda: editor.increase_font_size(), icon="size-up")
        self._btn_size_down = self._add_action("A-", "Decrease size (Ctrl+-)", lambda: editor.decrease_font_size(), icon="size-down")
        self._btn_font = self._add_action("Aa", "Cycle font (Ctrl+Shift+F)", editor.cycle_font_family, icon="font")
        self._new_group()

        self._btn_align = self._add_action("\u2261", "Alignment: left", self._cycle_alignment, icon="align-left")
        self._add_color_menu()
        self._new_group()

        self._add_action("🔗", "Insert link", self._prompt_link, icon="link")
        self._add_equation_button()
        self._add_table_button()
        self._insert_menu = self._add_insert_menu()
        self.add_insert_entry("Image...", self._prompt_image)
        self.add_insert_entry("Chemistry diagram", self._editor.new_chemistry)
        self.add_insert_entry("Flowchart / mind map", self._editor.new_flowchart)

        self._build_overflow()
        self._editor.cursorPositionChanged.connect(self.update_format_states)
        self._editor.currentCharFormatChanged.connect(lambda _: self.update_format_states())
        self.update_format_states()

    def _track(self, widget) -> QAction:
        action = self.addWidget(widget)
        self._groups[-1].append(action)
        return action

    def _new_group(self) -> None:
        self._seps.append(self.addSeparator())
        self._groups.append([])

    def _add_action(self, label: str, tooltip: str, callback, checkable: bool = False,
                    icon: str = "") -> QToolButton:
        button = QToolButton()
        button.setText(label)
        button.setToolTip(tooltip)
        button.setCheckable(checkable)
        button.setFixedSize(24, 24)
        button.clicked.connect(callback)
        self._track(button)
        if icon:
            self._icon_buttons.append((button, icon))
        return button

    def _add_insert_menu(self) -> QMenu:
        """One button for everything that is put into a note from outside it (pictures, and the
        editors that open in a window of their own). A new kind of content adds a line with
        :meth:`add_insert_entry`; the toolbar itself stays the same size."""
        button = QToolButton()
        button.setText("Insert")
        button.setFixedSize(34, 24)
        button.setToolTip("Insert image, chemistry diagram, flowchart...")
        button.setAccessibleName("Insert")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setProperty("menuButton", True)   # theme.py draws its arrow beside the text, not over it
        menu = QMenu(button)
        button.setMenu(menu)
        self._track(button)
        self._insert_button = button
        self._icon_buttons.append((button, "insert"))
        return menu

    _COLORS = (
        ("Red", "#e5484d"), ("Orange", "#f76b15"), ("Yellow", "#e2b714"), ("Green", "#30a46c"),
        ("Blue", "#3e8ef7"), ("Purple", "#8e4ec6"), ("Pink", "#e93d82"), ("Gray", "#8b8d98"),
    )

    @staticmethod
    def _swatch(color: str) -> QIcon:
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.transparent)
        from PySide6.QtGui import QPainter
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(color))
        painter.setPen(QColor(128, 128, 128))
        painter.drawEllipse(1, 1, 13, 13)
        painter.end()
        return QIcon(pixmap)

    def _add_color_menu(self) -> QMenu:
        """Text colour: a few readable presets, the theme's own colour, and a free choice."""
        button = QToolButton()
        button.setText("A")
        button.setFixedSize(34, 24)
        button.setToolTip("Text color")
        button.setAccessibleName("Text color")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setProperty("menuButton", True)
        button.setProperty("noArrow", True)
        button.setFixedSize(26, 24)
        menu = QMenu(button)
        for name, value in self._COLORS:
            action = menu.addAction(self._swatch(value), name)
            action.triggered.connect(lambda _=False, v=value: self._editor.set_text_color(QColor(v)))
        menu.addSeparator()
        menu.addAction("Custom...").triggered.connect(self._prompt_color)
        menu.addAction("Default color").triggered.connect(lambda _=False: self._editor.set_text_color(None))
        button.setMenu(menu)
        self._track(button)
        self._icon_buttons.append((button, "text-color"))
        return menu

    _ALIGN_STATES = (
        ("left", "align-left", Qt.AlignmentFlag.AlignLeft),
        ("center", "align-center", Qt.AlignmentFlag.AlignHCenter),
        ("right", "align-right", Qt.AlignmentFlag.AlignRight),
    )

    def _alignment_index(self, alignment) -> int:
        horizontal = alignment & Qt.AlignmentFlag.AlignHorizontal_Mask
        if horizontal & Qt.AlignmentFlag.AlignHCenter:
            return 1
        if horizontal & Qt.AlignmentFlag.AlignRight:
            return 2
        return 0

    def _show_alignment(self, alignment) -> None:
        """One button, three states: its icon and tooltip show the current alignment."""
        name, icon, _flag = self._ALIGN_STATES[self._alignment_index(alignment)]
        self._btn_align.setToolTip(f"Alignment: {name} (click to change; Ctrl+L / E / R)")
        self._btn_align.setProperty("qnIconName", icon)
        self._icon_buttons = [(b, icon if b is self._btn_align else n) for b, n in self._icon_buttons]
        if self._icon_color:
            icons.set_icon(self._btn_align, icon, self._icon_color, size=16)

    def _cycle_alignment(self) -> None:
        current = self._alignment_index(self._editor.textCursor().blockFormat().alignment())
        _name, _icon, flag = self._ALIGN_STATES[(current + 1) % 3]
        self._editor.set_alignment(flag)
        self.update_format_states()

    def _prompt_color(self) -> None:
        current = self._editor.textCursor().charFormat().foreground().color()
        color = QColorDialog.getColor(current if current.isValid() else QColor("#ffffff"),
                                      self, "Text color")
        if color.isValid():
            self._editor.set_text_color(color)

    def add_insert_entry(self, label: str, callback) -> None:
        self._insert_menu.addAction(label).triggered.connect(lambda _=False: callback())

    # -- responsive layout ---------------------------------------------------------------------

    def _build_overflow(self) -> None:
        button = QToolButton()
        button.setText("\u22ef")
        button.setToolTip("More formatting")
        button.setAccessibleName("More formatting")
        button.setFixedSize(30, 24)
        button.setProperty("menuButton", True)
        button.setProperty("noArrow", True)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more_menu = QMenu(button)
        self._more_menu.aboutToShow.connect(self._fill_more_menu)
        button.setMenu(self._more_menu)
        self._more_action = self.addWidget(button)
        self._more_button = button
        self._more_action.setVisible(False)
        self._icon_buttons.append((button, "more"))
        self._shown: set = set()                       # ids of the actions currently in the row

    _EDGE_PAD = 10                  # empty space before the first button and after the last

    def _element_width(self, action: QAction) -> int:
        """Pixels an item takes in the row: its real width (a fixed-size button, a divider, or
        the combo box's size hint) plus the gap the layout puts after it."""
        widget = self.widgetForAction(action)
        spacing = max(self.layout().spacing(), 0)
        if widget is None:
            return 10 + spacing
        if widget.maximumWidth() < 1000:                   # fixed size (the stylesheet zeroes min-width)
            return widget.maximumWidth() + spacing
        return widget.sizeHint().width() + spacing

    def _relayout(self) -> None:
        """Keep every button at its full size; whatever does not fit, from the end of the row,
        moves into the "More" menu."""
        sequence: list = []                                # (action, group index), in row order
        for i, group in enumerate(self._groups):
            if i:
                sequence.append((self._seps[i - 1], i))
            sequence.extend((a, i) for a in group)
        # QToolBar lays its row out edge to edge (contentsMargins are not applied), so the
        # padding is the leading spacer plus the same amount kept free on the right.
        room = self.width() - self._element_width(self._lead_action) - self._EDGE_PAD
        widths = [self._element_width(a) for a, _g in sequence]
        cut = len(sequence)
        if sum(widths) > room:
            room -= self._element_width(self._more_action)
            used, cut = 0, 0
            while cut < len(sequence) and used + widths[cut] <= room:
                used += widths[cut]
                cut += 1
            while cut and sequence[cut - 1][0] in self._seps:    # never end the row on a divider
                cut -= 1
        self._shown = {id(a) for a, _g in sequence[:cut]}
        for index, (action, _g) in enumerate(sequence):
            action.setVisible(index < cut)
        self._more_action.setVisible(cut < len(sequence))

    def _fill_more_menu(self) -> None:
        menu = self._more_menu
        menu.clear()
        for i, group in enumerate(self._groups):
            hidden = [a for a in group if id(a) not in self._shown]
            if not hidden:
                continue
            if menu.actions():
                menu.addSeparator()
            for action in hidden:
                widget = self.widgetForAction(action)
                if isinstance(widget, QComboBox):
                    sub = menu.addMenu(widget.accessibleName() or "Text style")
                    for k in range(widget.count()):
                        sub.addAction(widget.itemText(k)).triggered.connect(
                            lambda _=False, k=k, w=widget: w.setCurrentIndex(k))
                elif isinstance(widget, QToolButton) and widget.menu() is not None:
                    sub = menu.addMenu(widget.accessibleName() or widget.text() or "Insert")
                    sub.addActions(widget.menu().actions())
                elif isinstance(widget, QToolButton):
                    entry = menu.addAction(widget.icon(), widget.accessibleName() or widget.toolTip())
                    entry.setCheckable(widget.isCheckable())
                    entry.setChecked(widget.isChecked())
                    entry.triggered.connect(lambda _=False, b=widget: b.click())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._relayout)

    def apply_icons(self, color: str) -> None:
        """Use the drawn SVG icons (``resources/icons``) tinted with ``color``; a button whose
        file does not exist keeps its text."""
        self._icon_color = color
        for button, name in self._icon_buttons:
            if button.property("qnIconName"):
                icons.retint(button, color)
            else:
                icons.set_icon(button, name, color, size=16)
        self._relayout()

    def _add_equation_button(self) -> QToolButton:
        """One button for the equation editor; Visual / LaTeX is switched inside it."""
        button = QToolButton()
        button.setText("∑")
        button.setFixedSize(26, 24)
        button.setToolTip("Insert equation (Ctrl+Shift+E)")
        button.setAccessibleName("Insert equation")
        button.clicked.connect(self._editor.new_equation)
        self._track(button)
        self._icon_buttons.append((button, "equation"))
        return button

    def _add_table_button(self) -> QToolButton:
        """One button with every table command (insert, rows, columns, widths, delete); the ones
        that need a table are greyed out while the caret is not in one."""
        button = QToolButton()
        button.setText("\u25a6")
        button.setFixedSize(26, 24)
        button.setToolTip("Table (Ctrl+Shift+T)")
        button.setAccessibleName("Table")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setProperty("menuButton", True)
        button.setProperty("noArrow", True)
        self._table_menu = QMenu(button)
        self._table_menu.aboutToShow.connect(self._refresh_table_menu)
        button.setMenu(self._table_menu)
        self._table_in = None
        self._refresh_table_menu()
        self._track(button)
        self._icon_buttons.append((button, "table"))
        return button

    def _refresh_table_menu(self) -> None:
        self._table_menu.clear()
        self._editor.fill_table_menu(self._table_menu)
        self._table_in = self._editor.current_table() is not None

    def update_format_states(self) -> None:
        if (self._editor.current_table() is not None) != self._table_in:
            self._refresh_table_menu()          # the commands that need a table switch on / off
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

        self._show_alignment(cursor.blockFormat().alignment())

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
