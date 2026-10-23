"""The user's own LaTeX templates: catalogue, ``\\`` list, symbol list, settings."""
from __future__ import annotations

import dataclasses

import pytest

from app.settings import Settings
from equations.wysiwyg import catalog, favorites

from .conftest import make_model, type_seq

PYTH = {"name": "Pythagoras", "latex": "a^{2}+b^{2}=c^{2}", "alias": "pyth"}
HALF = {"name": "Half", "latex": "\\frac{‸}{2}", "alias": ""}


@pytest.fixture(autouse=True)
def clean_catalog():
    catalog.set_user_templates([])
    yield
    catalog.set_user_templates([])


def test_templates_join_the_catalogue_first():
    kept = catalog.set_user_templates([PYTH, HALF])
    assert kept == [PYTH, HALF]
    assert [e.label for e in catalog.user_templates()] == ["Pythagoras", "Half"]
    assert catalog.by_category()[0][0] == catalog.TEMPLATES_CATEGORY
    assert catalog.get("a^{2}+b^{2}=c^{2}").label == "Pythagoras"


def test_caret_is_the_mark_else_the_first_empty_braces_else_the_end():
    catalog.set_user_templates([HALF, {"name": "Frac", "latex": "\\binom{}{2}"}, PYTH])
    half, binom, pyth = catalog.user_templates()
    assert (half.id, half.caret) == (r"\frac{}{2}", len(r"\frac{"))
    assert binom.caret == len(r"\binom{")
    assert pyth.caret is None


def test_removing_templates_removes_the_entries():
    catalog.set_user_templates([PYTH])
    catalog.set_user_templates([])
    assert catalog.user_templates() == [] and catalog.get("a^{2}+b^{2}=c^{2}") is None


def test_bad_duplicate_and_builtin_templates_are_dropped():
    kept = catalog.set_user_templates([PYTH, PYTH, {"latex": "   "}, "junk", {"latex": r"\alpha"}, {"nolatex": 1}])
    assert kept == [PYTH]


def test_alias_keeps_letters_only():
    assert catalog.template_alias("py th-3!") == "pyth"
    assert catalog.clean_template({"latex": "x", "alias": "a1b"})["alias"] == "ab"


def test_backslash_list_finds_templates_by_shortcut_and_name_not_by_latex():
    catalog.set_user_templates([PYTH])
    assert [e.label for e in catalog.search("py", [], substring=False)] == ["Pythagoras"]
    assert [e.label for e in catalog.search("pyth", [], substring=False)] == ["Pythagoras"]
    assert "Pythagoras" not in [e.label for e in catalog.search("a", [], substring=False)]


def test_templates_come_first_in_the_empty_list():
    catalog.set_user_templates([PYTH])
    assert catalog.search("", [])[0].label == "Pythagoras"


def test_space_after_a_template_shortcut_inserts_it(real_provider):
    catalog.set_user_templates([HALF | {"alias": "half"}])
    m = type_seq(make_model(real_provider), list("\\half") + [" "])
    assert m.text == r"\frac{}{2}" and m.caret == len(r"\frac{") and not m.stale
    m.insert_text("x")
    assert m.text == r"\frac{x}{2}"


def test_space_after_unknown_command_is_still_plain(real_provider):
    m = type_seq(make_model(real_provider), list("\\zzz") + [" "])
    assert m.text == "\\zzz "


def test_a_selection_is_wrapped_by_a_template_with_a_slot(real_provider):
    catalog.set_user_templates([HALF])
    m = make_model(real_provider, "xy")
    m.select_all()
    e = catalog.user_templates()[0]
    m.insert_snippet(e.latex, e.caret)
    assert m.text == r"\frac{xy}{2}"


def test_favorites_keep_template_ids_once_loaded():
    catalog.set_user_templates([PYTH])
    items = [{"id": "a^{2}+b^{2}=c^{2}"}]
    assert favorites.normalize(items) == items
    catalog.set_user_templates([])
    assert favorites.normalize(items) == []


def test_settings_keep_clean_templates_only():
    s = dataclasses.replace(Settings(), equation_templates=[PYTH, {"latex": ""}, "x", {"latex": "y", "name": 3}]).clamped()
    assert s.equation_templates[0] == PYTH
    assert [t["latex"] for t in s.equation_templates] == ["a^{2}+b^{2}=c^{2}", "y"]
    assert Settings().equation_templates == []


# ---- the symbol list (Qt) -------------------------------------------------------------

@pytest.fixture
def palette(qapp):
    from ui.equation_palette import SymbolPalette
    p = SymbolPalette(None, templates=[PYTH])
    yield p
    p.deleteLater()


def test_all_symbols_list_starts_with_my_templates(palette):
    items = palette.all_flow().items()
    assert items[0] == {"sep": catalog.TEMPLATES_CATEGORY}
    assert items[1] == {"id": "a^{2}+b^{2}=c^{2}"}


def test_deleting_a_template_updates_every_list_and_saves(palette):
    palette.favorite_flow().set_items([{"id": "a^{2}+b^{2}=c^{2}"}, {"id": r"\alpha"}])
    seen = []
    palette.templatesChanged.connect(seen.append)
    fav = []
    palette.favoritesChanged.connect(fav.append)
    palette.set_templates([], notify=True)
    assert seen == [[]]
    assert fav == [[{"id": r"\alpha"}]]
    assert all(i.get("sep") != catalog.TEMPLATES_CATEGORY for i in palette.all_flow().items())


def test_search_finds_a_template(palette):
    palette._search.setText("pyth")
    assert palette.all_flow().items() == [{"id": "a^{2}+b^{2}=c^{2}"}]


def test_template_dialog_returns_a_cleaned_item(qapp):
    from ui.equation_template_dialog import TemplateDialog
    d = TemplateDialog(None, None)
    d._name.setText("  Half ")
    d._alias.setText("ha lf")
    d._latex.setText(r"\frac{‸}{2}")
    d._accept()
    assert d.result_item() == {"name": "Half", "latex": r"\frac{‸}{2}", "alias": "half"}


def test_template_dialog_rejects_empty_latex_and_builtin_shortcut(qapp):
    from ui.equation_template_dialog import TemplateDialog
    d = TemplateDialog(None, None)
    d._accept()
    assert d.result_item() is None
    d._latex.setText("x")
    d._alias.setText("alpha")
    d._accept()
    assert d.result_item() is None and "built-in" in d._status.text()
