"""EquationCanvas on its own: the part of the editor that is not a window.

The note editor will host a canvas inside its text (no widget of its own), so these
tests use a bare QWidget as host and an arbitrary origin, and check that drawing,
mouse mapping, keys and the completion list all follow that origin.
"""
import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QKeyEvent, QPainter
from PySide6.QtWidgets import QWidget

from equations import renderer
from equations.wysiwyg.fake_layout import FakeLayout
from tests.equation_fakes import FakeRaTeXBridge


@pytest.fixture
def make_canvas(qapp, resources_stub):
    hosts = []

    def make(latex="", origin=(30.0, 20.0)):
        from equations.wysiwyg.canvas import EquationCanvas
        renderer.set_bridge_factory(FakeRaTeXBridge)
        host = QWidget()
        host.resize(400, 200)
        host.show()
        hosts.append(host)
        state = {"origin": QPointF(*origin)}
        canvas = EquationCanvas(host, latex=latex, layout_provider=FakeLayout(),
                                font_point_size=20.0, origin_provider=lambda: state["origin"])
        canvas.set_focused(True)
        qapp.processEvents()
        return canvas, host, state

    yield make
    for h in hosts:
        h.close()
    renderer.set_bridge_factory(None)


def key(k, text="", mods=Qt.NoModifier):
    return QKeyEvent(QEvent.Type.KeyPress, k, mods, text)


def test_geometry_follows_the_origin(make_canvas):
    canvas, _host, state = make_canvas(r"\frac{a}{b}")
    a = canvas.px_from_em(1.0, 0.5)
    state["origin"] = QPointF(130.0, 70.0)
    b = canvas.px_from_em(1.0, 0.5)
    assert (b.x() - a.x(), b.y() - a.y()) == pytest.approx((100.0, 50.0))
    # and the inverse mapping agrees
    x, y = canvas.em_from_px(b.x(), b.y())
    assert (x, y) == pytest.approx((1.0, 0.5))


def test_paint_draws_inside_the_content_rect(make_canvas):
    canvas, host, state = make_canvas("x^2")
    w, h = canvas.content_size()
    img = QImage(400, 200, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    canvas.paint(p, QRectF(0, 0, 400, 200))
    p.end()
    ox, oy = state["origin"].x(), state["origin"].y()
    inside = outside = 0
    for yy in range(0, 200, 2):
        for xx in range(0, 400, 2):
            if img.pixelColor(xx, yy).alpha() > 0:
                if ox - 2 <= xx <= ox + w + 2 and oy - 2 <= yy <= oy + h + 2:
                    inside += 1
                else:
                    outside += 1
    assert inside > 0
    assert outside == 0


def test_click_places_the_caret_using_the_origin(make_canvas):
    canvas, _host, state = make_canvas("abc")
    n = next(n for n in canvas.model.doc.root.walk() if getattr(n, "w", 0) > 0)
    mid_y = n.y + (n.h + n.d) / 2

    def click_at(fraction):
        pt = canvas.px_from_em(n.x + n.w * fraction, mid_y)
        canvas.press(pt.x(), pt.y())
        canvas.release()
        return canvas.model.caret

    # (not on a boundary between two letters, where rounding could tip either way)
    near_start, near_end = click_at(0.1), click_at(0.9)
    assert near_start < near_end
    # the same clicks after the origin moved land in the same places: mapping uses the origin
    state["origin"] = QPointF(state["origin"].x() + 40, state["origin"].y() + 10)
    assert (click_at(0.1), click_at(0.9)) == (near_start, near_end)


def test_drag_selects(make_canvas):
    canvas, _host, _state = make_canvas("abcd")
    left = canvas.px_from_em(0.05, 0.3)
    right = canvas.px_from_em(10.0, 0.3)
    canvas.press(left.x(), left.y())
    canvas.move_to(right.x(), right.y())
    canvas.release()
    assert canvas.model.has_selection()


def test_keys_edit_and_unknown_keys_are_not_handled(make_canvas):
    canvas, _host, _state = make_canvas("")
    seen = []
    canvas.latexChanged.connect(seen.append)
    assert canvas.handle_key(key(Qt.Key_A, "a"))
    assert canvas.handle_key(key(Qt.Key_Slash, "/"))
    assert canvas.handle_key(key(Qt.Key_B, "b"))
    assert canvas.latex() == r"\frac{a}{b}"
    assert seen and seen[-1] == r"\frac{a}{b}"
    assert canvas.handle_key(key(Qt.Key_F5)) is False
    assert canvas.handle_key(key(Qt.Key_B, "b", Qt.AltModifier | Qt.ControlModifier)) is False


def test_ctrl_enter_finishes_and_escape_cancels(make_canvas):
    canvas, _host, _state = make_canvas("a")
    done, cancelled = [], []
    canvas.editingFinished.connect(lambda: done.append(1))
    canvas.cancelled.connect(lambda: cancelled.append(1))
    assert canvas.handle_key(key(Qt.Key_Return, "", Qt.ControlModifier))
    assert canvas.handle_key(key(Qt.Key_Escape))
    assert done == [1] and cancelled == [1]


def test_completion_list_follows_the_origin_and_hides_without_focus(make_canvas):
    canvas, host, state = make_canvas("")
    for ch in "\\alp":
        canvas.handle_key(key(Qt.Key_A, ch))
    assert canvas.completion_entries()
    assert canvas.popup is not None and canvas.popup.isVisible()
    first = canvas.popup.pos()
    state["origin"] = QPointF(state["origin"].x() + 50, state["origin"].y() + 20)
    canvas.reposition_popup()
    moved = canvas.popup.pos()
    assert (moved.x() - first.x(), moved.y() - first.y()) == (50, 20)
    assert canvas.wants_tab()
    canvas.set_focused(False)
    assert not canvas.popup.isVisible()


def test_blink_requests_repaints_only_while_focused(make_canvas):
    canvas, _host, _state = make_canvas("a")
    n = []
    canvas.repaintRequested.connect(lambda: n.append(1))
    canvas._toggle_caret()
    assert n
    canvas.set_focused(False)
    assert not canvas._blink.isActive()


def test_font_size_change_asks_the_host_to_remeasure(make_canvas):
    canvas, _host, _state = make_canvas("x^2")
    before = canvas.content_size()
    seen = []
    canvas.contentChanged.connect(lambda: seen.append(1))
    canvas.set_font_point_size(40.0)
    after = canvas.content_size()
    assert seen
    assert after[0] == pytest.approx(before[0] * 2, rel=0.05)


def test_commit_text_inserts(make_canvas):
    canvas, _host, _state = make_canvas("")
    canvas.commit_text("q")
    assert canvas.latex() == "q"
