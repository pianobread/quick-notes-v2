"""One description of every user-editable setting.

The Settings window builds its pages from this table (so a new setting is one row, not a
new hand-written widget plus a hand-copied line in ``result_settings``), and "Reset page"
reads the defaults from ``Settings()``.

Not listed here: ``appearance_mode`` and ``custom_presets`` (the theme tiles are a special
widget) and the window size/position (remembered automatically).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

CATEGORIES = ("Appearance", "Editor", "Equations", "Shortcuts", "Export", "Data & backup")


@dataclass(frozen=True)
class Field:
    key: str                     # attribute of app.settings.Settings
    label: str
    kind: str                    # bool | int | slider | float | choice | color | font | shortcut
    category: str
    description: str = ""
    minimum: float = 0
    maximum: float = 100
    step: float = 1
    suffix: str = ""
    scale: float = 1.0           # slider/spin shows value*scale (opacity 0.92 -> 92 %)
    choices: Tuple[Tuple[str, str], ...] = ()    # (stored value, caption)
    global_shortcut: bool = False                # may not be empty (Windows needs a key)
    group: str = ""              # heading inside the page


def _paper_choices() -> Tuple[Tuple[str, str], ...]:
    from pdfexport.options import PAPER_LABELS
    return tuple((k, v) for k, v in PAPER_LABELS.items())


def fields() -> List[Field]:
    return [
        # ---- Appearance (the theme tiles are added above these by the window)
        Field("background_style", "Background", "choice", "Appearance",
              "Solid: a plain colour. Acrylic: blurred, see-through. Mica: Windows 11 material.",
              choices=(("solid", "Solid"), ("acrylic", "Acrylic"), ("mica", "Mica")), group="Window"),
        Field("window_opacity", "Solid opacity", "slider", "Appearance",
              "How see-through the window background is in the Solid style. The Acrylic style keeps "
              "its own level, so switching styles never changes either. Text always stays sharp.",
              minimum=35, maximum=100, step=1, suffix=" %", scale=100.0, group="Window"),
        Field("acrylic_opacity", "Acrylic tint", "slider", "Appearance",
              "How strongly the window colour tints the blur in the Acrylic style (low = clear glass, "
              "high = nearly solid).",
              minimum=5, maximum=100, step=1, suffix=" %", scale=100.0, group="Window"),
        Field("corner_radius", "Corner radius", "slider", "Appearance", "", minimum=0, maximum=40,
              suffix=" px", group="Window"),
        Field("background_color", "Background colour", "color", "Appearance",
              "Overrides the theme's background. Panels, borders, text and hover colours are generated to "
              "match it. Reset to follow the theme.", group="Colour overrides"),
        Field("text_color", "Text colour", "color", "Appearance",
              "Made lighter or darker if it would be hard to read on the background.",
              group="Colour overrides"),
        Field("accent_color", "Accent colour", "color", "Appearance",
              "Links, selection and highlights. Adjusted if it would not stand out from the background.",
              group="Colour overrides"),
        # ---- Editor
        Field("editor_font", "Font", "font", "Editor"),
        Field("text_size", "Text size", "int", "Editor", minimum=8, maximum=48, suffix=" pt"),
        Field("classifier_enabled", "Highlight note blocks", "bool", "Editor",
              "Experimental. Tints blocks that look like a definition, key point, action, question, "
              "example or warning. Paint only: your notes are never changed.", group="Highlights"),
        Field("classifier_engine", "Highlight engine", "choice", "Editor",
              "Automatic uses the model when it is installed, otherwise simple rules. "
              "Rules and the model highlight the part of a sentence that carries the label; "
              "'Whole blocks' tints the whole paragraph (the first prototype).",
              choices=(("auto", "Automatic"), ("rules", "Rules only"),
                       ("blocks", "Whole blocks (rules)")), group="Highlights"),
        # ---- Equations
        Field("equation_font_size", "Default size", "int", "Equations",
              "Equations you have not resized follow this. Resize one with Ctrl+= / Ctrl+- or right-click.",
              minimum=8, maximum=96, suffix=" pt", group="Look"),
        Field("equation_color", "Colour", "color", "Equations",
              "Empty follows the text colour.", group="Look"),
        Field("equation_inline_editing", "Edit equations in the note", "bool", "Equations",
              "Click an equation to edit it right where it is. Off: equations open in their own "
              "window (right-click an equation, Edit in Window, always does).", group="Editing"),
        Field("equation_palette_open", "Show the symbol panel", "bool", "Equations",
              "A panel with symbols and matrix tools beside the note while an equation is being "
              "edited. The equation window's Symbols button is the same setting.", group="Editing"),
        Field("latex_paste_mode", "When pasting LaTeX", "choice", "Equations",
              "Automatic converts $...$, \\[...\\], \\begin{equation} ... as you paste (Ctrl+Z undoes it; "
              "Ctrl+Shift+V pastes plain text). Ask pastes the text and offers to convert it.",
              choices=(("auto", "Convert automatically"), ("ask", "Ask (show a chip)"),
                       ("never", "Never convert")), group="Copy and paste"),
        Field("latex_copy_format", "When copying equations as text", "choice", "Equations",
              "How an equation is written when you paste into a program that only takes text.",
              choices=(("dollar", "$...$  and  $$...$$"), ("paren", "\\(...\\)  and  \\[...\\]"),
                       ("bare", "Bare LaTeX"), ("fenced", "Markdown code")), group="Copy and paste"),
        # ---- Shortcuts
        Field("shortcut_toggle_window", "Show / hide window", "shortcut", "Shortcuts",
              "Works from any program.", global_shortcut=True, group="Global"),
        Field("shortcut_new_note", "New note", "shortcut", "Shortcuts", "Works from any program.",
              global_shortcut=True, group="Global"),
        Field("shortcut_move_up", "Move window up", "shortcut", "Shortcuts",
              "Only while Quick Notes is focused. \"Meta\" is the Windows key. Empty disables it.",
              group="Move the window"),
        Field("shortcut_move_down", "Move window down", "shortcut", "Shortcuts", "", group="Move the window"),
        Field("shortcut_move_left", "Move window left", "shortcut", "Shortcuts", "", group="Move the window"),
        Field("shortcut_move_right", "Move window right", "shortcut", "Shortcuts", "", group="Move the window"),
        Field("window_move_step", "Move step", "int", "Shortcuts", minimum=5, maximum=500, suffix=" px",
              group="Move the window"),
        Field("shortcut_toggle_backdrop", "Switch Solid / Acrylic", "shortcut", "Shortcuts",
              "Only while Quick Notes is focused. Each style keeps its own opacity.", group="Window and notes"),
        Field("shortcut_search_notes", "Search notes", "shortcut", "Shortcuts",
              "Opens the note list and puts the cursor in its search box.", group="Window and notes"),
        Field("shortcut_toggle_highlights", "Toggle highlights", "shortcut", "Shortcuts",
              "Only while Quick Notes is focused. Turns the experimental block highlights on or off.",
              group="Window and notes"),
        Field("shortcut_equation_mode", "Visual / LaTeX", "shortcut", "Shortcuts",
              "Switches the equation editor between the visual editor and LaTeX text.",
              group="Equation editor"),
        Field("shortcut_equation_symbols", "Show / hide symbols", "shortcut", "Shortcuts",
              "Shows or hides the symbol list in the equation editor.", group="Equation editor"),
        # ---- Export
        Field("pdf_paper", "Paper size", "choice", "Export", choices=_paper_choices()),
        Field("pdf_font_size", "Text size", "float", "Export",
              "Normal text in exported PDFs. Headings, equations and pictures scale with it.",
              minimum=7, maximum=24, step=0.5, suffix=" pt"),
        Field("pdf_margin_mm", "Page margin", "float", "Export", minimum=5, maximum=50, step=1, suffix=" mm"),
        Field("pdf_page_numbers", "Show page numbers", "bool", "Export"),
    ]


def fields_for(category: str) -> List[Field]:
    return [f for f in fields() if f.category == category]


def shortcut_conflicts(values: dict) -> dict:
    """``{key: other_key}`` for every shortcut that equals another one (empty ones never clash)."""
    seen: dict = {}
    clashes: dict = {}
    for f in fields():
        if f.kind != "shortcut":
            continue
        v = (values.get(f.key) or "").strip()
        if not v:
            continue
        if v in seen:
            clashes[f.key] = seen[v]
            clashes.setdefault(seen[v], f.key)
        else:
            seen[v] = f.key
    return clashes
