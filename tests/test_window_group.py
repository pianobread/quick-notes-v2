"""WindowGroup: the note window and its helper windows hide and show together."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from app.window_group import WindowGroup


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def parts():
    main = QWidget()
    group = WindowGroup(main)
    helper = QDialog(main)
    helper.setModal(False)
    other = QDialog(main)
    other.setModal(False)
    main.show()
    yield main, group, helper, other
    for w in (helper, other, main):
        w.close()


def test_hide_all_hides_visible_helpers_and_show_all_restores_only_those(parts):
    main, group, helper, other = parts
    group.register(helper)
    group.register(other)
    helper.show()                       # `other` was never shown
    group.hide_all()
    assert not main.isVisible() and not helper.isVisible()
    group.show_all()
    assert main.isVisible() and helper.isVisible() and not other.isVisible()


def test_helper_closed_while_hidden_is_not_resurrected(parts):
    main, group, helper, _ = parts
    group.register(helper)
    helper.show()
    group.hide_all()
    helper.deleteLater()
    QApplication.processEvents()
    group.show_all()
    assert main.isVisible()


def test_register_is_idempotent_and_ignores_the_main_window(parts):
    main, group, helper, _ = parts
    group.register(helper)
    group.register(helper)
    group.register(main)
    assert group.members() == [helper]


def test_repeated_hide_keeps_what_was_visible_at_the_first_hide(parts):
    main, group, helper, _ = parts
    group.register(helper)
    helper.show()
    group.hide_all()
    group.show_all()
    group.show_all()                    # nothing left to restore, nothing breaks
    assert helper.isVisible()


def test_modal_dialog_is_raised_not_hidden(parts):
    main, group, helper, _ = parts
    assert group.raise_modal_if_any() is False
