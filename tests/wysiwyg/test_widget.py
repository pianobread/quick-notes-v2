"""WysiwygEquationEditor under the offscreen Qt platform."""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest

from equations import renderer
from equations.wysiwyg.fake_layout import FakeLayout
from tests.equation_fakes import FakeRaTeXBridge


@pytest.fixture
def make_widget(qapp, resources_stub):
    created = []

    def make(latex="", provider=None, fake_bridge=True):
        from equations.wysiwyg import WysiwygEquationEditor
        if fake_bridge:
            renderer.set_bridge_factory(FakeRaTeXBridge)
        w = WysiwygEquationEditor(latex=latex, layout_provider=provider or FakeLayout())
        w.resize(420, 140)
        w.show()
        w.setFocus()
        qapp.processEvents()
        created.append(w)
        return w

    yield make
    for w in created:
        w.close()
    renderer.set_bridge_factory(None)


def center_of(w, pred):
    """Pixel centre of the first layout node matching ``pred``."""
    n = next(n for n in w.model.doc.root.walk() if pred(n))
    return w.px_from_em(n.x + n.w / 2, n.y + (n.h + n.d) / 2)


def test_set_latex_and_latex_roundtrip(make_widget):
    w = make_widget(r"\frac{a}{b}")
    assert w.latex() == r"\frac{a}{b}"
    w.set_latex("x^2")
    assert w.latex() == "x^2"
    assert w.sizeHint().width() > 0 and w.sizeHint().height() > 0


def test_grab_renders_something(make_widget):
    w = make_widget("abc")
    img = w.grab().toImage()
    assert not img.isNull() and img.width() == 420


def test_typing_via_key_events_emits_signal(make_widget):
    w = make_widget("")
    seen = []
    w.latexChanged.connect(seen.append)
    QTest.keyClicks(w, "a/b")
    assert w.latex() == r"\frac{a}{b}"
    assert seen and seen[-1] == r"\frac{a}{b}"


def test_special_keys(make_widget):
    w = make_widget(r"\frac{a}{b}")
    QTest.keyClick(w, Qt.Key_Home)
    QTest.keyClick(w, Qt.Key_Right)
    QTest.keyClick(w, Qt.Key_Right)
    assert w.model.caret > 0
    QTest.keyClick(w, Qt.Key_End)
    QTest.keyClick(w, Qt.Key_Backspace)
    assert w.latex().count("{") == w.latex().count("}")


def test_select_all_copy_and_undo(make_widget, qapp):
    w = make_widget("ab")
    QTest.keyClick(w, Qt.Key_A, Qt.ControlModifier)
    assert w.model.selected_text() == "ab"
    QTest.keyClick(w, Qt.Key_Delete)
    assert w.latex() == ""
    QTest.keyClick(w, Qt.Key_Z, Qt.ControlModifier)
    assert w.latex() == "ab"


def test_escape_and_enter_signals(make_widget):
    w = make_widget("a")
    done, cancelled = [], []
    w.editingFinished.connect(lambda: done.append(1))
    w.cancelled.connect(lambda: cancelled.append(1))
    QTest.keyClick(w, Qt.Key_Return, Qt.ControlModifier)      # Ctrl+Enter finishes; Enter is a new line
    QTest.keyClick(w, Qt.Key_Escape)
    assert done and cancelled


def test_mouse_click_places_caret_in_denominator(make_widget):
    w = make_widget(r"\frac{a}{b}")
    p = center_of(w, lambda n: n.role == "denominator")
    QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, QPoint(round(p.x()), round(p.y())))
    assert w.model.caret in (9, 10)


def test_drag_selects(make_widget):
    w = make_widget("abcd")
    glyphs = [n for n in w.model.doc.root.walk() if n.kind == "glyph"]
    a = w.px_from_em(glyphs[0].x + 0.001, glyphs[0].y + glyphs[0].h / 2)
    b = w.px_from_em(glyphs[2].right - 0.001, glyphs[2].y + glyphs[2].h / 2)
    QTest.mousePress(w, Qt.LeftButton, Qt.NoModifier, QPoint(round(a.x()), round(a.y())))
    QTest.mouseMove(w, QPoint(round(b.x()), round(b.y())))
    QTest.mouseRelease(w, Qt.LeftButton, Qt.NoModifier, QPoint(round(b.x()), round(b.y())))
    assert w.model.selected_text() == "abc"
    assert w.selection_rects_px()


def test_caret_rect_inside_widget(make_widget):
    w = make_widget(r"x^{2}")
    r = w.caret_rect_px()
    assert r is not None and w.rect().adjusted(-1, -1, 1, 1).contains(r.toRect())


def test_placeholder_rects_for_empty_slots(make_widget):
    w = make_widget(r"\frac{}{}")
    assert len(w.placeholder_rects_px()) == 2


def test_em_px_roundtrip(make_widget):
    w = make_widget("ab")
    pt = w.px_from_em(1.25, 0.5)
    x, y = w.em_from_px(pt.x(), pt.y())
    assert (x, y) == pytest.approx((1.25, 0.5))


def test_font_size_scales_geometry(make_widget):
    w = make_widget("ab")
    before = w.px_from_em(1, 0).x() - w.px_from_em(0, 0).x()
    w.set_font_point_size(w.font_point_size() * 2)
    after = w.px_from_em(1, 0).x() - w.px_from_em(0, 0).x()
    assert after == pytest.approx(before * 2)


def test_invalid_latex_keeps_widget_alive_and_signals(make_widget):
    w = make_widget("x")
    errors = []
    w.renderFailed.connect(errors.append)
    QTest.keyClicks(w, "\\bad")
    assert w.latex() == "x\\bad"
    assert errors
    img = w.grab().toImage()                      # paints with the last good render + error mark
    assert not img.isNull()


def test_invalid_initial_latex_paints_fallback(make_widget):
    w = make_widget(r"\frac{")
    assert not w.grab().toImage().isNull()


def test_colors_are_settable(make_widget):
    w = make_widget("a")
    w.set_text_color(QColor("#ff0000"))
    w.set_caret_color("#00ff00")
    w.set_selection_color(QColor(1, 2, 3, 4))
    w.set_placeholder_color(QColor("#abcdef"))
    w.set_background_color(QColor("#ffffff"))
    assert w.text_color().name() == "#ff0000"
    assert not w.grab().toImage().isNull()


def test_completion_popup_and_accept(make_widget):
    w = make_widget("")
    QTest.keyClicks(w, "\\alph")
    assert any(c[0] == "alpha" for c in w.completion_candidates())
    assert w.completion_rect() is not None
    QTest.keyClick(w, Qt.Key_Tab)
    assert w.latex() == r"\alpha"


def test_long_equation_scrolls_sideways_and_follows_the_caret(make_widget, qapp):
    w = make_widget("x+" * 80)
    w.resize(160, 140)
    qapp.processEvents()
    bar = w.horizontal_scroll_bar()
    assert bar.maximum() > 0 and bar.isVisible()          # it no longer runs off the edge
    # the caret is at the end: scrolled there, and inside the visible width
    r = w.caret_rect_px()
    assert bar.value() > 0 and 0 <= r.right() <= w.width()
    bar.setValue(0)
    assert w.caret_rect_px().right() > w.width()          # scrolled back: the end is off-screen again
    w.resize(4000, 140)
    qapp.processEvents()
    assert not bar.isVisible() and w.caret_rect_px().left() >= 0


def test_short_equation_has_no_scroll_bar(make_widget):
    w = make_widget("x")
    assert not w.horizontal_scroll_bar().isVisible()
