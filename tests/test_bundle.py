"""The .qnotes export bundle: round trip, UUID policy, hostile files, crashes."""
import json
import os
import uuid
import zipfile

import pytest

from storage import bundle
from storage.asset_store import AssetStore, hash_bytes
from storage.bundle import BundleError, import_bundle, inspect_bundle, plan_export, write_bundle
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import Database
from storage.manifest import canonical_json, manifest_hash_of
from storage.notes_repository import NotesRepository
from storage.refs import asset_uri, component_uri


class Install:
    """One installation: database, store, catalog, repository."""

    def __init__(self, root):
        self.db = Database(root / "n.db")
        self.db.connect()
        self.store = AssetStore(root / "assets")
        self.store.ensure_layout()
        self.catalog = AssetCatalog(self.db)
        self.repo = NotesRepository(self.db)
        self.components = ComponentService(self.store, self.catalog)

    def add_note(self, html, **kw):
        from utils.html_text import html_to_plain_text
        return self.repo.create(html, html_to_plain_text(html))

    def put(self, data):
        return self.components.store_blob(data, kind="media")

    def uuid_of(self, note):
        return self.repo.get_uuids([note.id])[note.id]


@pytest.fixture
def a(tmp_path):
    (tmp_path / "a").mkdir()
    inst = Install(tmp_path / "a")
    yield inst
    inst.db.close()


@pytest.fixture
def b(tmp_path):
    (tmp_path / "b").mkdir()
    inst = Install(tmp_path / "b")
    yield inst
    inst.db.close()


def export(inst, notes, path):
    plan = plan_export(inst.repo, inst.catalog, [n.id for n in notes])
    return write_bundle(plan, inst.store, path)


def rich_note(inst):
    pic = inst.put(b"picture-bytes-1")
    native = b'{"atoms": []}'
    handle = inst.components.create_manifest("chemistry", 1, {"smiles": "CCO"}, blob_data={"native": native})
    html = (
        f'<p>hello</p><img src="{asset_uri(pic)}" width="10" height="10">'
        f'<img src="{handle.uri}" alt="diagram"><img src="data:image/png;base64,AAAA">'
    )
    return inst.add_note(html), pic, handle


def test_round_trip_to_another_installation(a, b, tmp_path):
    note, pic, handle = rich_note(a)
    plain = a.add_note("<p>second</p>")
    report = export(a, [note, plain], tmp_path / "x.qnotes")
    assert report.complete and report.notes == 2 and report.assets == 2 and report.manifests == 1

    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.imported == 2 and result.complete and result.assets_added == 2

    imported = {n.content_html: n for n in b.repo.get_all()}
    assert note.content_html in imported and plain.content_html in imported
    copy = imported[note.content_html]
    assert b.uuid_of(copy) == a.uuid_of(note)                     # UUID travels
    assert b.store.read(pic) == b"picture-bytes-1"                 # asset, verified
    assert b.catalog.get_asset(pic).state == "present"
    stored = b.catalog.get_manifest(handle.hash)
    assert stored.json == a.catalog.get_manifest(handle.hash).json  # verbatim
    native_hash = stored.manifest.blobs["native"]
    assert b.store.read(native_hash) == b'{"atoms": []}'
    assert b.catalog.refs_of("note", copy.id) == {pic, handle.hash}  # index follows
    assert b.catalog.refs_of("manifest", handle.hash) == {native_hash}


def test_reimport_is_a_no_op(a, b, tmp_path):
    note, _, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")
    first = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    second = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert first.imported == 1 and second.imported == 0 and second.skipped_existing == 1
    assert len(b.repo.get_all()) == 1


def test_importing_back_into_the_source_skips_everything(a, tmp_path):
    note, _, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")
    result = import_bundle(tmp_path / "x.qnotes", a.repo, a.catalog, a.store)
    assert result.skipped_existing == 1 and result.total_notes == 0
    assert len(a.repo.get_all()) == 1


def test_same_uuid_different_content_becomes_a_copy_and_nothing_is_overwritten(a, b, tmp_path):
    note = a.add_note("<p>version one</p>")
    export(a, [note], tmp_path / "x.qnotes")
    import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    local = b.repo.get_all()[0]
    b.repo.update(local.id, "<p>edited on B</p>", "edited on B")
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.copies == 1 and result.imported == 0
    texts = sorted(n.plain_text for n in b.repo.get_all())
    assert texts == ["edited on B", "version one"]
    uuids = {b.uuid_of(n) for n in b.repo.get_all()}
    assert len(uuids) == 2                                         # the copy got a fresh UUID


def test_match_in_the_trash_is_imported_as_a_copy(a, b, tmp_path):
    note = a.add_note("<p>gone</p>")
    export(a, [note], tmp_path / "x.qnotes")
    import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    local = b.repo.get_all()[0]
    b.repo.soft_delete(local.id) if hasattr(b.repo, "soft_delete") else b.repo.delete(local.id)
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.copies == 1
    assert len(b.repo.get_all()) == 1                              # visible again, as a new note


def test_asset_missing_at_export_is_reported_and_note_keeps_its_reference(a, b, tmp_path):
    note, pic, _ = rich_note(a)
    a.store.path_for(pic).chmod(0o600)
    a.store.path_for(pic).unlink()
    report = export(a, [note], tmp_path / "x.qnotes")
    assert report.missing_assets == [pic] and not report.complete
    assert pic not in inspect_bundle(tmp_path / "x.qnotes").assets
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.imported == 1
    assert asset_uri(pic) in b.repo.get_all()[0].content_html     # reference never stripped


def test_damaged_asset_is_not_exported(a, tmp_path):
    note, pic, _ = rich_note(a)
    path = a.store.path_for(pic)
    path.chmod(0o600)
    path.write_bytes(b"picture-bytes-X")                           # same size, wrong content
    report = export(a, [note], tmp_path / "x.qnotes")
    assert pic in report.missing_assets


def test_missing_manifest_at_export_is_reported(a, tmp_path):
    ghost = "ab" * 32
    note = a.add_note(f'<p>x</p><img src="{component_uri(ghost)}">')
    report = export(a, [note], tmp_path / "x.qnotes")
    assert report.missing_manifests == [ghost]


def rewrite(src, dst, change):
    """Copy a bundle, letting ``change(name, data) -> data | None`` alter or drop entries."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = change(info.filename, zin.read(info))
            if data is not None:
                zout.writestr(info.filename, data)


def test_tampered_asset_entry_is_refused_and_never_enters_the_store(a, b, tmp_path):
    note, pic, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")
    rewrite(tmp_path / "x.qnotes", tmp_path / "bad.qnotes",
            lambda n, d: b"picture-bytes-X" if n == f"assets/{pic}" else d)
    result = import_bundle(tmp_path / "bad.qnotes", b.repo, b.catalog, b.store)
    assert pic in result.unavailable_assets and not result.complete
    assert not b.store.exists(pic)
    assert b.catalog.get_asset(pic) is None
    assert result.imported == 1                                    # the note itself still comes in


def test_asset_listed_but_absent_from_the_zip(a, b, tmp_path):
    note, pic, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")
    rewrite(tmp_path / "x.qnotes", tmp_path / "bad.qnotes", lambda n, d: None if n == f"assets/{pic}" else d)
    result = import_bundle(tmp_path / "bad.qnotes", b.repo, b.catalog, b.store)
    assert result.unavailable_assets[pic] == "not in the bundle"


def test_declared_size_must_match(a, b, tmp_path):
    note, pic, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")

    def change(name, data):
        if name == "bundle.json":
            doc = json.loads(data)
            doc["assets"][pic]["size"] += 1
            return json.dumps(doc).encode()
        return data

    rewrite(tmp_path / "x.qnotes", tmp_path / "bad.qnotes", change)
    assert pic in import_bundle(tmp_path / "bad.qnotes", b.repo, b.catalog, b.store).unavailable_assets


def test_manifest_whose_text_does_not_match_its_hash_is_refused(a, b, tmp_path):
    note, _, handle = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")

    def change(name, data):
        if name == "bundle.json":
            doc = json.loads(data)
            doc["manifests"][handle.hash] = doc["manifests"][handle.hash].replace("CCO", "CCC")
            return json.dumps(doc).encode()
        return data

    rewrite(tmp_path / "x.qnotes", tmp_path / "bad.qnotes", change)
    result = import_bundle(tmp_path / "bad.qnotes", b.repo, b.catalog, b.store)
    assert handle.hash in result.unavailable_manifests
    assert not b.catalog.has_manifest(handle.hash)


def test_manifest_of_an_unknown_type_travels_byte_for_byte(a, b, tmp_path):
    blob = a.put(b"future-blob")
    text = canonical_json({"type": "hologram", "schema_version": 9, "text": {}, "blobs": {"x": blob}, "extra": 1})
    mhash = manifest_hash_of(text)
    a.catalog.put_manifest_verbatim(mhash, text)
    note = a.add_note(f'<p>x</p><img src="{component_uri(mhash)}">')
    export(a, [note], tmp_path / "x.qnotes")
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.complete
    stored = b.catalog.get_manifest(mhash)
    assert stored.json == text and not stored.usable and b.store.read(blob) == b"future-blob"


def test_manifest_with_a_blob_that_did_not_arrive_is_not_stored(a, b, tmp_path):
    note, _, handle = rich_note(a)
    native = a.catalog.get_manifest(handle.hash).manifest.blobs["native"]
    export(a, [note], tmp_path / "x.qnotes")
    rewrite(tmp_path / "x.qnotes", tmp_path / "bad.qnotes", lambda n, d: None if n == f"assets/{native}" else d)
    result = import_bundle(tmp_path / "bad.qnotes", b.repo, b.catalog, b.store)
    assert handle.hash in result.unavailable_manifests
    assert not b.catalog.has_manifest(handle.hash)                 # never a manifest without its blobs
    assert result.imported == 1


# --- hostile or broken files ---------------------------------------------------


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries:
            z.writestr(name, data)


def good_doc(**over):
    doc = {"format": "quick_notes_bundle", "version": 1, "notes": [], "manifests": {}, "assets": {}}
    doc.update(over)
    return json.dumps(doc)


@pytest.mark.parametrize(
    "entries, text",
    [
        ([("bundle.json", "{")], "cannot be read"),
        ([("other.txt", "x")], "no bundle.json"),
        ([("bundle.json", good_doc(format="nope"))], "not a Quick Notes bundle"),
        ([("bundle.json", good_doc(version=2))], "newer"),
        ([("bundle.json", good_doc(version="1"))], "valid version"),
        ([("bundle.json", good_doc(notes="x"))], "notes list"),
        ([("bundle.json", "[]")], "not a Quick Notes bundle"),
        ([("bundle.json", good_doc()), ("bundle.json", good_doc())], "twice"),
    ],
)
def test_unusable_bundles_are_refused_cleanly(a, tmp_path, entries, text):
    path = tmp_path / "bad.qnotes"
    with pytest.warns(UserWarning) if len(entries) == 2 and entries[0][0] == entries[1][0] else _nullcontext():
        make_zip(path, entries)
    with pytest.raises(BundleError, match=text):
        import_bundle(path, a.repo, a.catalog, a.store)
    assert a.repo.get_all() == []


class _nullcontext:
    def __enter__(self): return self
    def __exit__(self, *exc): return False


def test_not_a_zip_and_is_bundle(a, tmp_path):
    p = tmp_path / "junk.qnotes"
    p.write_bytes(b"this is not a zip")
    assert not bundle.is_bundle(p)
    with pytest.raises(BundleError):
        import_bundle(p, a.repo, a.catalog, a.store)
    assert not bundle.is_bundle(tmp_path / "does-not-exist")


def test_oversized_bundle_json_is_refused(a, tmp_path, monkeypatch):
    make_zip(tmp_path / "x.qnotes", [("bundle.json", good_doc(notes=[{"content_html": "x" * 5000}]))])
    monkeypatch.setattr(bundle, "MAX_BUNDLE_JSON_BYTES", 1000)
    with pytest.raises(BundleError, match="too large"):
        inspect_bundle(tmp_path / "x.qnotes")


def test_hostile_entry_names_are_ignored_and_nothing_escapes(a, tmp_path):
    victim = tmp_path / "evil.txt"
    h = "c" * 64
    make_zip(
        tmp_path / "x.qnotes",
        [
            ("bundle.json", good_doc(assets={h: {"size": 1}}, notes=[{"content_html": "<p>ok</p>"}])),
            ("../evil.txt", "pwned"),
            ("assets/../../evil.txt", "pwned"),
            (f"assets/{h.upper()}", "x"),
            (f"/abs/{h}", "x"),
        ],
    )
    result = import_bundle(tmp_path / "x.qnotes", a.repo, a.catalog, a.store)
    assert not victim.exists()
    assert result.imported == 1 and h in result.unavailable_assets


def test_hostile_values_in_bundle_json(a, tmp_path):
    doc = good_doc(
        notes=[5, {"content_html": 3}, {"content_html": "  "}, {"content_html": "<p>fine</p>", "uuid": "not-a-uuid",
                                                              "created_at": "garbage", "modified_at": 7}],
        manifests={"../x": "{}", "d" * 64: 5},
        assets={"../../etc/passwd": {"size": 1}, "e" * 64: "weird"},
    )
    make_zip(tmp_path / "x.qnotes", [("bundle.json", doc)])
    result = import_bundle(tmp_path / "x.qnotes", a.repo, a.catalog, a.store)
    assert result.imported == 1 and result.invalid_notes == 3
    assert len(result.unavailable_manifests) == 2
    assert a.repo.get_all()[0].plain_text.strip() == "fine"


def test_naive_and_missing_timestamps_import(a, tmp_path):
    make_zip(tmp_path / "x.qnotes", [("bundle.json", good_doc(notes=[
        {"content_html": "<p>t</p>", "created_at": "2020-01-02T03:04:05", "modified_at": None}]))])
    assert import_bundle(tmp_path / "x.qnotes", a.repo, a.catalog, a.store).imported == 1


# --- crash behaviour -----------------------------------------------------------------


def test_export_failure_leaves_no_file_no_part_and_keeps_an_existing_bundle(a, tmp_path, monkeypatch):
    note, _, _ = rich_note(a)
    target = tmp_path / "x.qnotes"
    export(a, [note], target)
    before = target.read_bytes()

    def boom(path):
        raise OSError("disk full")

    monkeypatch.setattr(bundle, "_fsync_path", boom)
    with pytest.raises(OSError):
        export(a, [note], target)
    assert target.read_bytes() == before                           # old one untouched
    assert not list(tmp_path.glob("*.part"))
    fresh = tmp_path / "new.qnotes"
    with pytest.raises(OSError):
        export(a, [note], fresh)
    assert not fresh.exists() and not list(tmp_path.glob("*.part"))


def test_export_that_does_not_verify_is_not_published(a, tmp_path, monkeypatch):
    note, _, _ = rich_note(a)
    real = bundle.inspect_bundle

    def lying(path, check_assets=False):
        info = real(path, check_assets=check_assets)
        info.bad_assets["f" * 64] = "simulated"
        return info

    monkeypatch.setattr(bundle, "inspect_bundle", lying)
    with pytest.raises(BundleError):
        export(a, [note], tmp_path / "x.qnotes")
    assert not (tmp_path / "x.qnotes").exists() and not list(tmp_path.glob("*.part"))


def test_crash_half_way_through_import_then_rerun_completes_without_duplicates(a, b, tmp_path, monkeypatch):
    notes = [a.add_note(f"<p>n{i}</p>") for i in range(4)]
    export(a, notes, tmp_path / "x.qnotes")
    real = b.repo.import_note
    calls = {"n": 0}

    def flaky(*args, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("power cut")
        return real(*args, **kw)

    monkeypatch.setattr(b.repo, "import_note", flaky)
    with pytest.raises(RuntimeError):
        import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert len(b.repo.get_all()) == 2                              # whole notes only
    monkeypatch.setattr(b.repo, "import_note", real)
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.imported == 2 and result.skipped_existing == 2
    assert sorted(n.plain_text for n in b.repo.get_all()) == ["n0", "n1", "n2", "n3"]


def test_failed_asset_store_does_not_stop_the_notes(a, b, tmp_path, monkeypatch):
    note, pic, _ = rich_note(a)
    export(a, [note], tmp_path / "x.qnotes")
    monkeypatch.setattr(b.store, "put_file", lambda p: (_ for _ in ()).throw(OSError("AV lock")))
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert result.imported == 1 and pic in result.unavailable_assets
    assert not list(b.store.tmp_dir.glob("*.part"))               # staging debris removed


def test_import_stops_when_asked(a, b, tmp_path):
    notes = [a.add_note(f"<p>n{i}</p>") for i in range(3)]
    export(a, notes, tmp_path / "x.qnotes")
    result = import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store, should_stop=lambda: True)
    assert result.total_notes == 0 and b.repo.get_all() == []


# --- other pieces ------------------------------------------------------------------------


def test_bundle_with_no_assets_dedupes_and_pictures_shared_between_notes_are_stored_once(a, b, tmp_path):
    pic = a.put(b"shared")
    n1 = a.add_note(f'<p>1</p><img src="{asset_uri(pic)}">')
    n2 = a.add_note(f'<p>2</p><img src="{asset_uri(pic)}">')
    report = export(a, [n1, n2], tmp_path / "x.qnotes")
    assert report.assets == 1
    with zipfile.ZipFile(tmp_path / "x.qnotes") as z:
        assert [n for n in z.namelist() if n.startswith("assets/")] == [f"assets/{pic}"]


def test_json_import_uses_uuid_to_skip_and_copy(a):
    from app.note_manager import NoteManager
    manager = NoteManager(a.repo)
    u = str(uuid.uuid4())
    entry = {"uuid": u, "content_html": "<p>j</p>", "created_at": "2024-01-01T00:00:00+00:00"}
    assert manager.import_notes([entry]) == 1
    assert manager.import_notes([entry]) == 0                      # unchanged: skipped
    assert manager.import_notes([{**entry, "content_html": "<p>j2</p>"}]) == 1   # copy
    assert manager.import_notes([{"content_html": "<p>old format</p>"}]) == 1    # no uuid at all
    assert manager.import_notes([{"uuid": "garbage", "content_html": "<p>g</p>"}]) == 1
    assert len(a.repo.get_all()) == 4


def test_old_notes_with_inline_pictures_still_round_trip(a, b, tmp_path):
    html = '<p>old</p><img src="data:image/png;base64,iVBORw0KGgo=">'
    export(a, [a.add_note(html)], tmp_path / "x.qnotes")
    import_bundle(tmp_path / "x.qnotes", b.repo, b.catalog, b.store)
    assert b.repo.get_all()[0].content_html == html


def test_put_manifest_verbatim_guards(a):
    blob = "9" * 64
    text = canonical_json({"type": "t", "schema_version": 1, "text": {}, "blobs": {"n": blob}})
    h = manifest_hash_of(text)
    with pytest.raises(Exception, match="does not match"):
        a.catalog.put_manifest_verbatim("1" * 64, text)
    with pytest.raises(Exception, match="not registered"):
        a.catalog.put_manifest_verbatim(h, text)
    assert not a.catalog.has_manifest(h)
    real = a.put(b"blob-9")
    text = canonical_json({"type": "t", "schema_version": 1, "text": {}, "blobs": {"n": real}})
    assert a.catalog.put_manifest_verbatim(manifest_hash_of(text), text) is True
    assert a.catalog.put_manifest_verbatim(manifest_hash_of(text), text) is False
