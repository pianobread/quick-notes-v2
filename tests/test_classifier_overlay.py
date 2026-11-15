"""Qt side of the note classifier: the Qt block builder (and its parity with the markup
builder), the paint-only overlay, and its settings."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
import time

import pytest
from PySide6.QtGui import QFont, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtWidgets import QApplication, QTextEdit

from app.palette import contrast, parse_color
from app.settings import Settings
from app.settings_schema import fields
from classify.features import format_features
from classify.markup import from_markup
from ui.classifier_adapter import blocks_from_document
from ui.classifier_overlay import ClassifierOverlay, tint_for
from ui.editor import NoteEditor

SAMPLE = [
    "# Monads",
    "A monad is a type constructor with two operations.",
    "- [ ] email the maintainer",
    "- a plain bullet",
    "Some **bold** words in the middle?",
    "**Remember: caches follow content**",
    "",
    "For example, Maybe wraps an optional value.",
    "Warning: never share your API keys.",
]


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


def _bold(on: bool) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)
    return fmt


def fill(editor: NoteEditor, lines) -> None:
    """Build the document the way the editor's own commands do (set_heading, checkbox glyph,
    bullet lists, bold runs), from the markup used by the label files."""
    editor.clear()
    cursor = editor.textCursor()
    first = True
    for line in lines:
        if not first:
            cursor.insertBlock(QTextBlockFormatReset())
            cursor.setCharFormat(_bold(False))
        first = False
        body = line
        heading = 0
        m = re.match(r"^(#{1,3})\s+(.*)$", body)
        if m:
            heading, body = len(m.group(1)), m.group(2)
        m = re.match(r"^[-*]\s+\[[ xX]\]\s+(.*)$", body)
        checkbox = bool(m)
        if m:
            body = "☐ " + m.group(1)
        else:
            m = re.match(r"^[-*+]\s+(.*)$", body)
            if m:
                body = m.group(1)
                cursor.createList(QTextListFormat.Style.ListDisc)
        if heading:
            fmt = QTextCharFormat()
            fmt.setFontPointSize({1: 20, 2: 16, 3: 14}[heading])
            fmt.setFontWeight(QFont.Weight.Bold)
            cursor.insertText(body, fmt)
            continue
        for i, part in enumerate(re.split(r"\*\*", body)):
            if part:
                cursor.insertText(part, _bold(i % 2 == 1))
    editor.setTextCursor(cursor)


def QTextBlockFormatReset():
    from PySide6.QtGui import QTextBlockFormat
    return QTextBlockFormat()


@pytest.fixture
def editor():
    ed = NoteEditor()
    ed.resize(500, 600)
    return ed


# ------------------------------------------------------------------ parity

def test_qt_and_markup_builders_give_identical_feature_vectors(editor):
    fill(editor, SAMPLE)
    qt_blocks = [info for _, info in blocks_from_document(editor.document())]
    md_blocks = from_markup(SAMPLE)
    assert [b.text for b in qt_blocks] == [b.text for b in md_blocks]
    for q, m in zip(qt_blocks, md_blocks):
        assert format_features(q) == pytest.approx(format_features(m), abs=1e-6), q.text


def test_inline_objects_and_blank_blocks_are_ignored(editor):
    editor.clear()
    cursor = editor.textCursor()
    cursor.insertText("before ￼ after")
    cursor.insertBlock()
    cursor.insertText("￼")          # a block holding only an equation
    cursor.insertBlock()
    cursor.insertBlock()
    pairs = blocks_from_document(editor.document())
    assert [info.text for _, info in pairs] == ["before after"]


# ------------------------------------------------------------------ overlay

def _selected_blocks(editor):
    return [sel.cursor.block().text() for sel in editor.extraSelections()]


def test_overlay_highlights_labelled_blocks_and_nothing_else(editor):
    fill(editor, SAMPLE)
    editor.classifier_overlay.configure(True, ["def", "key", "act", "q", "ex", "warn"])
    shown = _selected_blocks(editor)
    assert "A monad is a type constructor with two operations." in shown
    assert any("email the maintainer" in t for t in shown)
    assert "- a plain bullet" not in shown and "a plain bullet" not in shown
    assert "# Monads" not in shown and "Monads" not in shown


def test_overlay_never_changes_stored_content_or_history(editor):
    fill(editor, SAMPLE)
    editor.document().setModified(False)
    editor.document().clearUndoRedoStacks()
    html, plain = editor.to_html(), editor.toPlainText()
    revision = editor.document().revision()
    changed = []
    editor.content_changed.connect(lambda: changed.append(1))

    editor.classifier_overlay.configure(True, ["def", "key", "act", "q", "ex", "warn"])
    assert editor.extraSelections()                      # highlights are really there
    editor.classifier_overlay.configure(False, [])
    editor.classifier_overlay.configure(True, ["q"])

    assert editor.to_html() == html and editor.toPlainText() == plain
    assert not editor.document().isModified()
    assert not editor.document().isUndoAvailable() and not editor.document().isRedoAvailable()
    assert editor.document().revision() == revision
    assert changed == []                                 # no autosave trigger


def test_turning_off_clears_all_highlights(editor):
    fill(editor, SAMPLE)
    editor.classifier_overlay.configure(True, ["def"])
    assert editor.extraSelections()
    editor.classifier_overlay.configure(False, ["def"])
    assert editor.extraSelections() == []


def test_label_filter_limits_what_is_shown(editor):
    fill(editor, SAMPLE)
    editor.classifier_overlay.configure(True, ["warn"])
    assert _selected_blocks(editor) == ["Warning: never share your API keys."]


def test_overlay_composes_with_other_extra_selections(editor):
    fill(editor, SAMPLE)
    other = QTextEdit.ExtraSelection()
    other.cursor = QTextCursor(editor.document().begin())
    editor.set_extra_selections_for("search", [other])
    editor.classifier_overlay.configure(True, ["def"])
    assert len(editor.extraSelections()) == 2
    editor.classifier_overlay.configure(False, [])
    assert len(editor.extraSelections()) == 1            # search survived the overlay switching off
    editor.set_extra_selections_for("search", [])
    assert editor.extraSelections() == []


def test_edits_refresh_after_the_debounce_and_stale_positions_do_not_matter(editor):
    fill(editor, ["- [ ] pay rent"])
    overlay = editor.classifier_overlay
    overlay.configure(True, ["act"])
    assert len(editor.extraSelections()) == 1
    cursor = QTextCursor(editor.document())
    cursor.insertText("A line inserted above\n")         # shifts every position
    assert overlay._timer.isActive()                     # debounced, not recomputed per keystroke
    overlay.refresh()
    assert [s.cursor.block().text() for s in editor.extraSelections()] == ["☐ pay rent"]


def test_tooltip_names_the_labels(editor):
    fill(editor, SAMPLE)
    editor.classifier_overlay.configure(True, ["def", "act"])
    block = editor.document().findBlockByNumber(1)
    assert editor.classifier_overlay.tooltip_for_block(block) == "Definition"
    assert editor.classifier_overlay.tooltip_for_block(editor.document().begin()) == ""


def test_hide_and_restore_keeps_highlights(editor):
    fill(editor, SAMPLE)
    editor.classifier_overlay.configure(True, ["def"])
    count = len(editor.extraSelections())
    editor.show()
    editor.hide()
    editor.show()
    assert len(editor.extraSelections()) == count


def test_an_engine_failure_turns_highlights_off_without_raising(editor, monkeypatch):
    fill(editor, SAMPLE)
    overlay = editor.classifier_overlay
    overlay.configure(True, ["def"])

    def boom(*a, **k):
        raise RuntimeError("encoder exploded")

    monkeypatch.setattr(overlay._engine(), "classify", boom)
    overlay.refresh()
    assert editor.extraSelections() == [] and not overlay.enabled


def test_toggle_flips_the_state(editor):
    fill(editor, SAMPLE)
    overlay = editor.classifier_overlay
    assert overlay.toggle() is True and overlay.enabled
    assert overlay.toggle() is False and editor.extraSelections() == []


# ------------------------------------------------------------------ colours

@pytest.mark.parametrize("bg,fg", [("#1e1e1e", "#f0f0f0"), ("#ffffff", "#111111"),
                                    ("#f4ecd8", "#3b2f1e"), ("#2e3440", "#eceff4"),
                                    ("#808080", "#ffffff")])
def test_tint_keeps_text_readable_in_every_theme(bg, fg):
    for label in ("def", "key", "act", "q", "ex", "warn"):
        color = tint_for(label, parse_color(bg), parse_color(fg))
        a = color.alpha() / 255
        blended = tuple(round(parse_color(bg)[i] * (1 - a) + (color.red(), color.green(), color.blue())[i] * a)
                        for i in range(3))
        # Weakened until readable, unless even the faintest tint cannot satisfy it (then it is near-invisible).
        assert contrast(parse_color(fg), blended) >= 4.5 or color.alpha() <= 14, (bg, fg, label)


def test_recolour_republishes(editor):
    fill(editor, SAMPLE)
    overlay = editor.classifier_overlay
    overlay.configure(True, ["def"])
    published = []
    overlay.selections_changed.connect(lambda sels: published.append(len(sels)))
    overlay.set_colors("#ffffff", "#000000")             # a theme change
    assert published == [1]
    overlay.set_colors("#ffffff", "#000000")             # same colours: nothing to redo
    assert published == [1]


# ------------------------------------------------------------------ scale

def test_two_thousand_blocks_refresh_is_fast_enough(editor):
    lines = [f"Line {i}: a monad is a thing number {i}" if i % 3 == 0 else f"Plain line {i}" for i in range(2000)]
    fill(editor, lines)
    overlay = editor.classifier_overlay
    overlay.configure(True, ["def"])
    start = time.perf_counter()
    overlay.refresh()
    first = time.perf_counter() - start
    start = time.perf_counter()
    overlay.refresh()
    second = time.perf_counter() - start
    print(f"2000 blocks: first refresh {first * 1000:.0f} ms, cached {second * 1000:.0f} ms")
    assert first < 5.0 and second < 2.0                  # generous: a regression guard, not a budget


# ------------------------------------------------------------------ settings

def test_settings_defaults_and_clamping():
    s = Settings()
    assert s.classifier_enabled is False and s.shortcut_toggle_highlights == "Ctrl+Shift+H"
    bad = Settings(classifier_labels="warn, nonsense ,def", classifier_engine="quantum", classifier_enabled=1)
    c = bad.clamped()
    assert c.classifier_labels == "def,warn" and c.classifier_engine == "auto" and c.classifier_enabled is True
    assert Settings(classifier_labels="").clamped().classifier_labels == ""


def test_schema_rows_point_at_real_settings_fields():
    names = {f.key for f in fields()}
    for key in ("classifier_enabled", "classifier_engine", "shortcut_toggle_highlights"):
        assert key in names and hasattr(Settings(), key)


# ------------------------------------------------------------------ spans inside a block

SPAN_SAMPLE = [
    "Photosynthesis is the process plants use to make sugar, but don't confuse it with respiration.",
    "- [ ] email the maintainer",
    "We talked for a long time about many other things and **the budget froze** apparently",
]


def _painted(editor):
    return [(s.cursor.selectedText(), s.cursor.block().text()) for s in editor.extraSelections()]


def test_qt_and_markup_builders_agree_on_bold_ranges(editor):
    fill(editor, SPAN_SAMPLE)
    qt = [info for _, info in blocks_from_document(editor.document())]
    md = from_markup(SPAN_SAMPLE)
    from classify.span_markup import parse_block
    ours = [parse_block(line)[0] for line in SPAN_SAMPLE]
    assert [b.text for b in qt] == [b.text for b in ours]
    for q, m in zip(qt, ours):
        assert q.bold_ranges == m.bold_ranges, q.text
    assert qt[2].bold_ranges == ((qt[2].text.index("the budget"), qt[2].text.index(" apparently")),)
    assert len(md) == len(qt)


def test_rules_paint_the_clause_not_the_whole_paragraph(editor):
    fill(editor, SPAN_SAMPLE)
    editor.classifier_overlay.configure(True, ["def", "warn", "act", "key"], "rules")
    painted = [text for text, _ in _painted(editor)]
    assert "Photosynthesis is the process plants use to make sugar" in painted
    assert "don't confuse it with respiration" in painted
    assert "email the maintainer" in painted             # the checkbox glyph is not painted
    assert "the budget froze" in painted                 # a bold phrase inside a long sentence
    assert not any(t.startswith("We talked") for t in painted)


def test_blocks_engine_keeps_the_whole_block_highlight(editor):
    fill(editor, SPAN_SAMPLE)
    editor.classifier_overlay.configure(True, ["def", "warn"], "blocks")
    sel = editor.extraSelections()
    assert sel and sel[0].cursor.block().text().startswith("Photosynthesis")
    assert not sel[0].cursor.hasSelection()              # full-width selection, no character range


def test_span_painting_survives_objects_and_collapsed_spaces(editor):
    editor.clear()
    cursor = editor.textCursor()
    cursor.insertText("see \ufffc  then   ok,  never   leave the  stove")
    editor.classifier_overlay.configure(True, ["warn"], "rules")
    painted = [text for text, _ in _painted(editor)]
    assert painted == ["never   leave the  stove"]       # exact raw characters, nothing shifted


def test_span_highlights_change_nothing_stored(editor):
    fill(editor, SPAN_SAMPLE)
    editor.document().setModified(False)
    editor.document().clearUndoRedoStacks()
    html, revision = editor.to_html(), editor.document().revision()
    editor.classifier_overlay.configure(True, ["def", "warn", "act", "key"], "rules")
    assert editor.extraSelections()
    assert editor.to_html() == html and editor.document().revision() == revision
    assert not editor.document().isModified()


def test_tooltip_depends_on_where_you_point(editor):
    fill(editor, SPAN_SAMPLE)
    overlay = editor.classifier_overlay
    overlay.configure(True, ["def", "warn"], "rules")
    block = editor.document().findBlockByNumber(0)
    text = block.text()
    assert overlay.tooltip_for_block(block, 5) == "Definition"
    assert overlay.tooltip_for_block(block, text.index("confuse")) == "Warning"
    assert overlay.tooltip_for_block(block) == "Definition, Warning"


def test_a_model_that_cannot_load_falls_back_to_rules(editor, tmp_path):
    fill(editor, SPAN_SAMPLE)
    editor.classifier_overlay.model_dir = str(tmp_path)          # empty folder
    editor.classifier_overlay.configure(True, ["warn"], "auto")
    assert [t for t, _ in _painted(editor)] == ["don't confuse it with respiration"]


def test_overlay_keeps_refreshing_while_the_model_catches_up(editor, monkeypatch):
    fill(editor, SPAN_SAMPLE)
    overlay = editor.classifier_overlay

    class Slow:
        name = "slow"
        pending = 2

        def classify(self, blocks):
            from classify.span_engine import RulesSpanEngine
            result = RulesSpanEngine().classify(blocks)
            self.pending -= 1
            return result

    overlay._classifier = Slow()
    overlay._enabled = True
    calls = []
    monkeypatch.setattr("ui.classifier_overlay.QTimer.singleShot", lambda ms, fn: calls.append(ms))
    overlay.refresh()
    assert calls == [40]                                        # asked to run again
    overlay.refresh()                                           # the model has caught up now
    assert calls == [40]                                        # no further refresh requested


def test_the_blocks_engine_setting_is_accepted():
    assert Settings(classifier_engine="blocks").clamped().classifier_engine == "blocks"
    assert Settings(classifier_engine="nonsense").clamped().classifier_engine == "auto"
