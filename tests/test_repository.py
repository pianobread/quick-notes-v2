import pytest

from storage.database import Database
from storage.notes_repository import NotesRepository


@pytest.fixture
def repository(tmp_path):
    db = Database(tmp_path / "test_notes.db")
    db.connect()
    yield NotesRepository(db)
    db.close()


def test_create_and_get(repository):
    note = repository.create("<p>Hello</p>", "Hello")
    assert note.id is not None
    fetched = repository.get(note.id)
    assert fetched.plain_text == "Hello"


def test_update(repository):
    note = repository.create("<p>Original</p>", "Original")
    updated = repository.update(note.id, "<p>Changed</p>", "Changed")
    assert updated.plain_text == "Changed"
    assert updated.modified_at >= note.created_at


def test_delete(repository):
    note = repository.create("<p>Bye</p>", "Bye")
    repository.delete(note.id)
    assert repository.get(note.id) is None


def test_get_all_orders_by_modified_desc(repository):
    first = repository.create("<p>First</p>", "First")
    second = repository.create("<p>Second</p>", "Second")
    all_notes = repository.get_all()
    assert [n.id for n in all_notes] == [second.id, first.id]


def test_search_matches_content(repository):
    repository.create("<p>Buy milk</p>", "Buy milk")
    repository.create("<p>Call mom</p>", "Call mom")
    results = repository.search("milk")
    assert len(results) == 1
    assert results[0].plain_text == "Buy milk"


def test_search_empty_query_returns_all(repository):
    repository.create("<p>A</p>", "A")
    repository.create("<p>B</p>", "B")
    assert len(repository.search("")) == 2


def test_persistence_across_connections(tmp_path):
    db_path = tmp_path / "persist.db"
    db1 = Database(db_path)
    db1.connect()
    repo1 = NotesRepository(db1)
    note = repo1.create("<p>Persisted</p>", "Persisted")
    db1.close()

    db2 = Database(db_path)
    db2.connect()
    repo2 = NotesRepository(db2)
    fetched = repo2.get(note.id)
    assert fetched is not None
    assert fetched.plain_text == "Persisted"
    db2.close()
