"""Stage 3: moving pictures from note HTML into the asset store."""
import base64
import io
import struct
import zlib

import pytest

from storage.asset_inline import inline_asset_uris
from storage.asset_store import AssetStore, hash_bytes
from storage.catalog import AssetCatalog
from storage.database import Database
from storage.notes_repository import NotesRepository
from storage.picture_migration import MigrationAborted, PictureMigration, decode_data_uri, snapshot_hook
from storage.refs import asset_uri
from storage.safety import list_snapshots, pinned_snapshots, prune_snapshots, create_snapshot, pin_snapshot


def png(seed: int = 0) -> bytes:
    """A real, tiny PNG (distinct per seed)."""
    def chunk(tag, body):
        c = struct.pack(">I", len(body)) + tag + body
        return c + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    raw = b"\x00" + bytes([seed % 256, 0, 0, 255])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def uri(data: bytes, mime="image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def page(*uris, extra=""):
    return "<p>hello</p>" + "".join(f'<img src="{u}" width="10" height="10">' for u in uris) + extra


def sniff_validate(data: bytes) -> bool:
    return data.startswith(b"\x89PNG")


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "n.db"); db.connect()
    store = AssetStore(tmp_path / "assets"); store.ensure_layout()
    repo = NotesRepository(db)
    yield db, store, repo, tmp_path
    db.close()


def run(env, **kw):
    db, store, repo, _ = env
    return PictureMigration(repo, store, sniff_validate, **kw).run()


def test_note_is_migrated_and_only_src_changes(env):
    db, store, repo, _ = env
    p = png(1)
    html = page(uri(p), extra="<p>tail</p>")
    note = repo.create(html, "hello")
    before = repo.get(note.id)
    r = run(env)
    after = repo.get(note.id)
    h = hash_bytes(p)
    assert after.content_html == html.replace(uri(p), asset_uri(h))
    assert store.read(h) == p
    assert r.notes_migrated == 1 and r.complete and r.pictures_stored == 1
    assert after.modified_at == before.modified_at and after.plain_text == before.plain_text
    assert repo.list_revisions(note.id) == []          # not a user edit: no history entry
    cat = AssetCatalog(db)
    assert cat.get_asset(h).mime == "image/png" and cat.refs_of("note", note.id) == {h}


def test_same_picture_is_stored_once_and_rerun_is_a_no_op(env):
    db, store, repo, _ = env
    p = png(2)
    a = repo.create(page(uri(p), uri(p)), "a")
    b = repo.create(page(uri(p)), "b")
    r = run(env)
    assert r.notes_migrated == 2 and len(list(store.iter_hashes())) == 1
    again = run(env)
    assert again.notes_migrated == 0 and again.complete


def test_undecodable_picture_stays_inline_and_is_reported(env):
    db, store, repo, _ = env
    good, bad = png(3), b"not an image at all"
    html = page(uri(good), uri(bad), uri(b"zz", "image/png").replace("base64,", "base64,@@@@"))
    note = repo.create(html, "t")
    r = run(env)
    new = repo.get(note.id).content_html
    assert asset_uri(hash_bytes(good)) in new and uri(bad) in new
    assert len(r.left_inline) == 2 and r.complete


def test_revisions_are_migrated_too(env):
    db, store, repo, _ = env
    p = png(4)
    note = repo.create(page(uri(p)), "t")
    repo.update(note.id, page(uri(p)) + "<p>more</p>", "t more")
    assert len(repo.list_revisions(note.id)) == 1
    r = run(env)
    assert r.notes_migrated == 1 and r.revisions_migrated == 1
    rev = repo.list_revisions(note.id)[0]
    assert "data:" not in rev.content_html
    assert AssetCatalog(db).refs_of("revision", rev.id) == {hash_bytes(p)}
    assert db.connection.execute("SELECT COUNT(*) FROM notes WHERE instr(content_html,'data:image')>0").fetchone()[0] == 0


def test_trashed_notes_are_migrated(env):
    db, store, repo, _ = env
    note = repo.create(page(uri(png(5))), "t")
    repo.delete(note.id)
    run(env)
    assert "asset://" in repo.list_trash()[0].content_html


def test_resume_after_interruption(env):
    db, store, repo, _ = env
    ids = [repo.create(page(uri(png(i))), f"n{i}").id for i in range(10, 16)]
    calls = {"n": 0}
    def stop():
        calls["n"] += 1
        return calls["n"] > 3
    first = PictureMigration(repo, store, sniff_validate).run(should_stop=stop)
    assert first.stopped and not first.complete and first.notes_migrated == 3
    second = run(env)
    assert second.complete and second.notes_migrated == 3
    assert all("data:" not in repo.get(i).content_html for i in ids)


def test_edit_between_read_and_commit_is_never_overwritten(env):
    db, store, repo, _ = env
    p, q = png(20), png(21)
    note = repo.create(page(uri(p)), "t")

    class Racing(PictureMigration):
        done = False
        def stage(self, u):
            out = super().stage(u)
            if not Racing.done:                      # the user types while we stage
                Racing.done = True
                repo.update(note.id, page(uri(p), uri(q)) + "<p>user edit</p>", "t edit")
            return out

    r = Racing(repo, store, sniff_validate).run()
    final = repo.get(note.id).content_html
    assert "user edit" in final and "data:" not in final       # edit kept, both pictures migrated
    assert r.complete and asset_uri(hash_bytes(q)) in final


def test_crash_after_storing_before_commit_changes_nothing(env):
    db, store, repo, _ = env
    p = png(30)
    html = page(uri(p))
    note = repo.create(html, "t")
    class Boom(NotesRepository):
        def migration_rewrite(self, *a, **k):
            raise RuntimeError("power cut")
    r = PictureMigration(Boom(db), store, sniff_validate).run()
    assert repo.get(note.id).content_html == html            # still inline, intact
    assert r.errors and not r.complete
    assert store.exists(hash_bytes(p))                       # only an orphan file
    assert run(env).complete and "asset://" in repo.get(note.id).content_html


def test_failed_commit_rolls_back_catalog_rows(env):
    db, store, repo, _ = env
    note = repo.create(page(uri(png(31))), "t")
    db.connection.execute("DROP TABLE asset_refs")           # make the transaction fail midway
    r = run(env)
    assert r.errors
    assert "data:" in repo.get(note.id).content_html
    assert db.connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 0


def test_snapshot_is_taken_first_pinned_and_reused(env):
    db, store, repo, tmp = env
    note = repo.create(page(uri(png(40))), "t")
    backups = tmp / "backups"
    r = PictureMigration(repo, store, sniff_validate, take_snapshot=snapshot_hook(db, backups)).run()
    snaps = [s for s in list_snapshots(backups) if s.label == "prepictures"]
    assert len(snaps) == 1 and r.snapshot == snaps[0].path.name and r.snapshot in pinned_snapshots(backups)
    from tests.snapshot_util import open_snapshot
    old = open_snapshot(snaps[0])
    assert "data:image" in old.execute("SELECT content_html FROM notes").fetchone()[0]   # originals preserved
    old.close()
    repo.create(page(uri(png(41))), "u")
    again = PictureMigration(repo, store, sniff_validate, take_snapshot=snapshot_hook(db, backups)).run()
    assert again.snapshot == r.snapshot and len([s for s in list_snapshots(backups) if s.label == "prepictures"]) == 1


def test_snapshot_failure_aborts_before_any_change(env):
    db, store, repo, _ = env
    html = page(uri(png(50)))
    note = repo.create(html, "t")
    def fail(): raise OSError("disk full")
    with pytest.raises(MigrationAborted):
        PictureMigration(repo, store, sniff_validate, take_snapshot=fail).run()
    assert repo.get(note.id).content_html == html and list(store.iter_hashes()) == []


def test_pinned_snapshot_survives_pruning(env):
    db, store, repo, tmp = env
    repo.create("<p>x</p>", "x")
    backups = tmp / "b"
    first = create_snapshot(db, backups, "prepictures")
    pin_snapshot(backups, first.path.name)
    import time; time.sleep(0.01)
    second = create_snapshot(db, backups, "prepictures")     # newer, same label, not pinned
    removed = prune_snapshots(backups, keep_per_label=1, protect_with_notes=0)
    assert first.path.exists() and second.path.exists() and not removed
    unpin = __import__("storage.safety", fromlist=["unpin_snapshot"]).unpin_snapshot
    unpin(backups, first.path.name)
    prune_snapshots(backups, keep_per_label=1, protect_with_notes=0)
    assert not first.path.exists() and second.path.exists()   # released: normal rules again


def test_with_worker_threads_gives_same_result(env):
    db, store, repo, _ = env
    ids = [repo.create(page(uri(png(i)), uri(png(i + 100))), "t").id for i in range(60, 70)]
    r = PictureMigration(repo, store, sniff_validate, workers=4).run()
    assert r.notes_migrated == 10 and r.complete and r.pictures_stored == 20
    assert all("data:" not in repo.get(i).content_html for i in ids)


def test_single_quoted_and_percent_encoded_sources(env):
    db, store, repo, _ = env
    p = png(80)
    html = "<img src='" + uri(p) + "'>"
    note = repo.create(html, "t")
    run(env)
    assert repo.get(note.id).content_html == f"<img src='{asset_uri(hash_bytes(p))}'>"
    assert decode_data_uri("data:text/plain,a%20b") == ("text/plain", b"a b")


# -- the resolver that other consumers use --------------------------------------------------

def test_inline_asset_uris_round_trip_and_leaves_unresolvable_alone(env):
    db, store, repo, _ = env
    p = png(90)
    h = store.put_bytes(p)
    missing = "f" * 64
    html = f'<img src="{asset_uri(h)}"><img src="{asset_uri(missing)}">'
    out = inline_asset_uris(html, store.read)
    assert uri(p) in out and asset_uri(missing) in out and asset_uri(h) not in out
    assert inline_asset_uris("<p>x</p>", store.read) == "<p>x</p>"
    assert inline_asset_uris(html, None) == html


def test_exclude_leaves_chosen_targets_alone_and_failures_are_listed(env):
    db, store, repo, _ = env
    a = repo.create(page(uri(png(1))), "a").id
    b = repo.create(page(uri(png(2))), "b").id
    result = PictureMigration(repo, store, sniff_validate).run(exclude=lambda kind, i: (kind, i) == ("note", a))
    assert result.notes_migrated == 1 and "data:" in repo.get(a).content_html and "data:" not in repo.get(b).content_html
    assert PictureMigration(repo, store, sniff_validate).run().notes_migrated == 1        # picked up later
    assert "data:" not in repo.get(a).content_html


def test_a_failed_target_is_reported_for_the_caller_to_skip(env):
    db, store, repo, _ = env
    nid = repo.create(page(uri(png(3))), "x").id

    class Boom(NotesRepository):
        def migration_rewrite(self, *a, **k):
            raise RuntimeError("db hiccup")

    boom = Boom(db)
    result = PictureMigration(boom, store, sniff_validate).run()
    assert result.failed == [("note", nid)] and result.errors
