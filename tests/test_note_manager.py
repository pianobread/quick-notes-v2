import pytest

from app.note_manager import NoteManager
from storage.database import Database
from storage.notes_repository import NotesRepository


@pytest.fixture
def manager(tmp_path):
    db = Database(tmp_path / "manager_test.db")
    db.connect()
    repo = NotesRepository(db)
    yield NoteManager(repo)
    db.close()


def test_create_note_becomes_current(manager):
    note = manager.create_note()
    assert manager.current_note.id == note.id


def test_save_current_note_updates_content(manager):
    manager.create_note()
    manager.save_current_note("<p>Hello world</p>")
    assert manager.current_note.plain_text == "Hello world"


def test_save_without_current_note_creates_one(manager):
    manager.save_current_note("<p>Implicit note</p>")
    assert manager.current_note is not None
    assert manager.current_note.plain_text == "Implicit note"


def test_delete_current_note_clears_current(manager):
    note = manager.create_note()
    manager.delete_note(note.id)
    assert manager.current_note is None


def test_delete_other_note_keeps_current(manager):
    note_a = manager.create_note()
    note_b = manager.create_note()
    manager.delete_note(note_a.id)
    assert manager.current_note.id == note_b.id


def test_previous_note_navigation_and_hide_toggle(manager):
    note_a = manager.create_note()
    manager.save_current_note("<p>Note A</p>")

    note_b = manager.create_note()
    manager.save_current_note("<p>Note B</p>")
    # The anchor is now note_b (most recently created/opened).

    assert manager.current_note.id == note_b.id
    assert not manager.is_showing_previous_note()

    previous = manager.navigate_to_previous_note()
    assert previous.id == note_a.id
    assert manager.current_note.id == note_a.id

    # Now that we're displaying the previous note, the "already there"
    # check should be true, telling the caller to hide instead of
    # navigating again.
    assert manager.is_showing_previous_note()

    # Pressing again should resolve to the *same* previous note, not
    # cycle further back, since the anchor never moved.
    previous_again = manager.navigate_to_previous_note()
    assert previous_again.id == note_a.id


def test_previous_note_with_only_one_note(manager):
    note = manager.create_note()
    previous = manager.navigate_to_previous_note()
    assert previous.id == note.id


def test_previous_note_with_no_notes_returns_none():
    from storage.database import Database as _Database

    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        db = _Database(Path(tmp) / "empty.db")
        db.connect()
        manager = NoteManager(NotesRepository(db))
        assert manager.navigate_to_previous_note() is None
        db.close()


def test_opening_a_note_resets_anchor(manager):
    note_a = manager.create_note()
    manager.create_note()
    note_c = manager.create_note()

    # Deliberately open note_a from the note list; this should become
    # the new anchor for previous-note navigation.
    manager.open_note(note_a.id)
    previous = manager.compute_previous_note()
    # note_a is the oldest note, so there's nothing older; falls back to
    # the most recently modified note instead.
    assert previous.id == note_c.id
