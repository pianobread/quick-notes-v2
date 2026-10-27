"""AssetStore: content addressing, the file-first write protocol, crash safety."""
import os
import stat
import threading

import pytest

from storage import asset_store as asset_module
from storage.asset_store import (
    CORRUPT,
    MISSING,
    OK,
    WRONG_SIZE,
    AssetCorrupt,
    AssetError,
    AssetMissing,
    AssetStore,
    InvalidAssetHash,
    check_hash,
    hash_bytes,
)

DATA = b"hello asset store" * 100


class Crash(BaseException):
    """Simulated process death (BaseException so nothing 'handles' it)."""


def store_at(tmp_path, **kw):
    s = AssetStore(tmp_path / "assets", **kw)
    s.ensure_layout()
    return s


def stray_tmp(store):
    return sorted(p.name for p in store.tmp_dir.iterdir())


# ---- basics ---------------------------------------------------------------------

def test_put_bytes_names_the_file_by_its_hash_and_round_trips(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    assert h == hash_bytes(DATA)
    assert s.path_for(h) == s.objects_dir / h[:2] / h
    assert s.exists(h) and s.size_of(h) == len(DATA)
    assert s.read(h) == DATA
    assert stray_tmp(s) == []


def test_objects_are_read_only(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    assert s.path_for(h).stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0


def test_identical_bytes_dedupe_and_do_not_rewrite(tmp_path):
    steps = []
    s = store_at(tmp_path, on_step=steps.append)
    h1 = s.put_bytes(DATA)
    inode = s.path_for(h1).stat().st_ino
    steps.clear()
    h2 = s.put_bytes(DATA)
    assert h1 == h2
    assert "tmp_written" not in steps and "renamed" not in steps
    assert s.path_for(h1).stat().st_ino == inode
    assert list(s.iter_hashes()) == [h1]


def test_empty_asset_is_allowed(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(b"")
    assert s.read(h) == b""


def test_put_file_streams_and_matches_put_bytes(tmp_path):
    big = os.urandom(3 * 1024 * 1024 + 17)  # several chunks
    src = tmp_path / "big.bin"
    src.write_bytes(big)
    s = store_at(tmp_path)
    h = s.put_file(src)
    assert h == hash_bytes(big)
    assert s.read(h) == big
    assert s.put_bytes(big) == h
    assert stray_tmp(s) == []


def test_put_file_of_existing_asset_leaves_no_tmp(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(DATA)
    s = store_at(tmp_path)
    s.put_bytes(DATA)
    s.put_file(src)
    assert stray_tmp(s) == []


# ---- hash validation (hashes become file names) --------------------------------------

@pytest.mark.parametrize(
    "bad",
    ["", "abc", "../../etc/passwd", "A" * 64, "g" * 64, "a" * 63, "a" * 65, None, 5, "a" * 64 + "/x"],
)
def test_malformed_hashes_are_rejected(tmp_path, bad):
    s = store_at(tmp_path)
    with pytest.raises(InvalidAssetHash):
        check_hash(bad)
    with pytest.raises(InvalidAssetHash):
        s.path_for(bad)


# ---- fault injection: crash at every protocol step ---------------------------------------

@pytest.mark.parametrize("crash_at", ["hashed", "exists_check", "tmp_written", "renamed"])
def test_crash_at_any_step_never_leaves_a_torn_object(tmp_path, crash_at):
    def hook(step):
        if step == crash_at:
            raise Crash(step)

    s = store_at(tmp_path, on_step=hook)
    with pytest.raises(Crash):
        s.put_bytes(DATA)

    h = hash_bytes(DATA)
    # The object is either absent or complete and valid. Never anything in between.
    if s.exists(h):
        assert s.verify(h, expected_size=len(DATA), deep=True) == OK
        assert s.read(h) == DATA
    else:
        assert crash_at != "renamed"

    # A fresh store object (a restart) sweeps debris and can store the same bytes.
    restarted = AssetStore(tmp_path / "assets")
    restarted.sweep_tmp()
    assert stray_tmp(restarted) == []
    assert restarted.put_bytes(DATA) == h
    assert restarted.verify(h, expected_size=len(DATA), deep=True) == OK


@pytest.mark.parametrize("crash_at", ["hashed", "tmp_written", "renamed"])
def test_put_file_crash_at_any_step_is_safe(tmp_path, crash_at):
    src = tmp_path / "f.bin"
    src.write_bytes(DATA)

    def hook(step):
        if step == crash_at:
            raise Crash(step)

    s = store_at(tmp_path, on_step=hook)
    with pytest.raises(Crash):
        s.put_file(src)
    h = hash_bytes(DATA)
    if s.exists(h):
        assert s.verify(h, deep=True) == OK
    restarted = AssetStore(tmp_path / "assets")
    restarted.sweep_tmp()
    assert restarted.put_file(src) == h
    assert restarted.verify(h, expected_size=len(DATA), deep=True) == OK


def test_unreadable_source_leaves_nothing_behind(tmp_path):
    s = store_at(tmp_path)
    with pytest.raises(FileNotFoundError):
        s.put_file(tmp_path / "does-not-exist")
    assert stray_tmp(s) == []
    assert list(s.iter_hashes()) == []


def test_torn_object_with_wrong_size_is_replaced_by_a_good_write(tmp_path):
    s = store_at(tmp_path)
    h = hash_bytes(DATA)
    torn = s.path_for(h)
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_bytes(DATA[:10])
    os.chmod(torn, 0o444)
    assert s.verify(h, expected_size=len(DATA)) == WRONG_SIZE
    assert s.put_bytes(DATA) == h
    assert s.read(h) == DATA


# ---- Windows-style contention on the final rename ------------------------------------------

def test_rename_is_retried_while_the_file_is_held(tmp_path, monkeypatch):
    sleeps = []
    s = store_at(tmp_path, sleep=sleeps.append, rename_backoff=0.01)
    real = os.replace
    failures = {"left": 3}

    def flaky(src, dst):
        if failures["left"] > 0:
            failures["left"] -= 1
            raise PermissionError("held by antivirus")
        return real(src, dst)

    monkeypatch.setattr(asset_module.os, "replace", flaky)
    h = s.put_bytes(DATA)
    assert s.read(h) == DATA
    assert sleeps == [0.01, 0.02, 0.04]  # backs off


def test_rename_gives_up_cleanly_when_the_file_stays_locked(tmp_path, monkeypatch):
    s = store_at(tmp_path, sleep=lambda _s: None, rename_retries=3)

    def locked(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(asset_module.os, "replace", locked)
    with pytest.raises(AssetError, match="file in use"):
        s.put_bytes(DATA)
    monkeypatch.undo()
    assert stray_tmp(s) == []  # no debris
    assert not s.exists(hash_bytes(DATA))


# ---- fsync must use writable handles (Windows rule) -----------------------------------------

def test_asset_writes_work_under_the_windows_fsync_rule(tmp_path, monkeypatch):
    import errno

    fcntl = pytest.importorskip("fcntl")
    real = os.fsync

    def windows_like(fd):
        if (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) == os.O_RDONLY:
            raise OSError(errno.EBADF, "Bad file descriptor")
        return real(fd)

    monkeypatch.setattr(asset_module.os, "fsync", windows_like)
    s = store_at(tmp_path)
    assert s.read(s.put_bytes(DATA)) == DATA


# ---- reading, verifying, quarantine ---------------------------------------------------------

def test_read_of_missing_asset(tmp_path):
    s = store_at(tmp_path)
    with pytest.raises(AssetMissing):
        s.read("a" * 64)


def damage(store, h, data=b"x" * 5):
    path = store.path_for(h)
    os.chmod(path, 0o666)
    path.write_bytes(data)


def test_read_refuses_damaged_bytes_but_can_be_told_not_to_check(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    damage(s, h, b"y" * len(DATA))  # same size, different bytes
    with pytest.raises(AssetCorrupt):
        s.read(h)
    assert s.read(h, verify=False) == b"y" * len(DATA)


def test_verify_levels(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    assert s.verify(h) == OK
    assert s.verify(h, expected_size=len(DATA), deep=True) == OK
    assert s.verify("b" * 64) == MISSING
    assert s.verify(h, expected_size=len(DATA) + 1) == WRONG_SIZE
    damage(s, h, b"z" * len(DATA))
    assert s.verify(h, expected_size=len(DATA)) == OK  # fast mode cannot see it
    assert s.verify(h, expected_size=len(DATA), deep=True) == CORRUPT
    damage(s, h, b"z")
    assert s.verify(h, expected_size=len(DATA)) == WRONG_SIZE


def test_quarantine_moves_never_deletes(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    damage(s, h, b"bad")
    moved = s.quarantine(h)
    assert moved is not None and moved.read_bytes() == b"bad"
    assert not s.exists(h)
    assert s.quarantine("c" * 64) is None
    # After quarantine the good bytes can be stored again (for example from off-site).
    assert s.put_bytes(DATA) == h
    assert s.read(h) == DATA


def test_iter_hashes_ignores_foreign_files(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    (s.objects_dir / "ab").mkdir(exist_ok=True)
    (s.objects_dir / "ab" / "notes.txt").write_text("x")
    (s.objects_dir / "zz-not-a-shard").mkdir(exist_ok=True)
    (s.objects_dir / "stray-file").write_text("x")
    wrong_shard = s.objects_dir / "cd" / ("ef" + "0" * 62)
    wrong_shard.parent.mkdir(exist_ok=True)
    wrong_shard.write_text("x")
    assert list(s.iter_hashes()) == [h]


def test_sweep_tmp_cutoff(tmp_path):
    import time

    s = store_at(tmp_path)
    old, new = s.tmp_dir / "old.part", s.tmp_dir / "new.part"
    old.write_text("x")
    new.write_text("x")
    past = time.time() - 3600
    os.utime(old, (past, past))
    assert s.sweep_tmp(older_than=time.time() - 60) == 1
    assert not old.exists() and new.exists()
    assert s.sweep_tmp() == 1
    assert stray_tmp(s) == []


# ---- files only: safe from worker threads ------------------------------------------------------

def test_concurrent_identical_puts_produce_one_good_object(tmp_path):
    s = store_at(tmp_path)
    errors, hashes = [], []

    def work():
        try:
            hashes.append(s.put_bytes(DATA))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert set(hashes) == {hash_bytes(DATA)}
    assert list(s.iter_hashes()) == [hash_bytes(DATA)]
    assert s.verify(hash_bytes(DATA), expected_size=len(DATA), deep=True) == OK
    assert stray_tmp(s) == []


def test_asset_store_never_opens_the_database():
    """Guard for the one-writer rule: this module must stay files-only."""
    import inspect

    source = inspect.getsource(asset_module)
    assert "sqlite3" not in source
    assert "storage.database" not in source


def test_identical_object_appearing_mid_write_is_accepted_not_replaced(tmp_path, monkeypatch):
    """A second writer finishes the same bytes between our check and our rename.
    We must succeed and leave one good object and no debris. (The narrowest
    Windows window, the winner re-locking the file between our chmod and our
    rename, is handled in _publish but is not reproduced by this test.)"""
    holder = {}
    real_replace = os.replace

    def windows_replace(src, dst):
        if os.path.exists(dst) and not os.access(dst, os.W_OK) or (
            os.path.exists(dst) and not (os.stat(dst).st_mode & stat.S_IWUSR)
        ):
            raise PermissionError("cannot replace a read-only file")
        return real_replace(src, dst)

    monkeypatch.setattr(asset_module.os, "replace", windows_replace)

    def hook(step):
        if step == "tmp_written" and "done" not in holder:
            holder["done"] = True
            other = AssetStore(tmp_path / "assets")
            other.put_bytes(DATA)  # the competing writer

    s = store_at(tmp_path, on_step=hook)
    h = s.put_bytes(DATA)
    assert s.read(h) == DATA
    assert stray_tmp(s) == []
    assert list(s.iter_hashes()) == [h]


# ---- review fixes: same size is not proof of content ----------------------------------------

def quarantined(store):
    return sorted(p.read_bytes() for p in store.quarantine_dir.iterdir()) if store.quarantine_dir.exists() else []


def test_same_size_corrupt_object_is_repaired_by_put_bytes_and_kept_as_evidence(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    bad = b"Z" * len(DATA)  # same length, different bytes
    damage(s, h, bad)
    assert s.put_bytes(DATA) == h          # used to "succeed" and leave the corrupt object
    assert s.read(h) == DATA               # verified read now passes
    assert quarantined(s) == [bad]         # the damaged file is kept, not destroyed
    assert stray_tmp(s) == []


def test_same_size_corrupt_object_is_repaired_by_put_file(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(DATA)
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    damage(s, h, b"Q" * len(DATA))
    assert s.put_file(src) == h
    assert s.read(h) == DATA
    assert len(quarantined(s)) == 1


def test_publish_does_not_trust_a_same_size_corrupt_winner(tmp_path):
    """A same-length corrupt file appears at the target between our check and our
    rename. It must be replaced by our verified bytes, not mistaken for 'done'."""
    h = hash_bytes(DATA)
    fired = {}

    def hook(step):
        if step == "tmp_written" and not fired:
            fired["x"] = True
            target = AssetStore(tmp_path / "assets").path_for(h)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"W" * len(DATA))

    s = store_at(tmp_path, on_step=hook)
    assert s.put_bytes(DATA) == h
    assert s.read(h) == DATA
    assert quarantined(s) == [b"W" * len(DATA)]
    assert stray_tmp(s) == []


def test_publish_keeps_a_valid_winner(tmp_path):
    h = hash_bytes(DATA)
    fired = {}

    def hook(step):
        if step == "tmp_written" and not fired:
            fired["x"] = True
            AssetStore(tmp_path / "assets").put_bytes(DATA)

    s = store_at(tmp_path, on_step=hook)
    assert s.put_bytes(DATA) == h
    assert s.read(h) == DATA
    assert quarantined(s) == []  # a valid object is never quarantined
    assert stray_tmp(s) == []


# ---- review fixes: only "no such file" means "not stored" --------------------------------------

def test_io_error_while_checking_is_raised_not_treated_as_missing(tmp_path, monkeypatch):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    real_stat = type(s.path_for(h)).stat

    def denied(self, *a, **k):
        if self.name == h:
            raise PermissionError("access denied")
        return real_stat(self, *a, **k)

    monkeypatch.setattr(type(s.path_for(h)), "stat", denied)
    with pytest.raises(AssetError, match="cannot read"):
        s.put_bytes(DATA)          # must not fall through to a write that could overwrite
    with pytest.raises(AssetError):
        s.verify(h)
    monkeypatch.undo()
    assert s.read(h) == DATA       # untouched
    assert quarantined(s) == [] and stray_tmp(s) == []


# ---- review fixes: new directories are made durable ---------------------------------------------

def test_new_shard_directory_fsyncs_its_parent_and_the_store_root(tmp_path, monkeypatch):
    synced = []
    monkeypatch.setattr(asset_module, "_fsync_dir", lambda d: synced.append(os.fspath(d)))
    s = AssetStore(tmp_path / "assets")      # nothing exists yet: no ensure_layout()
    h = s.put_bytes(DATA)
    assert os.fspath(s.root.parent) in synced               # root's entry in its parent
    assert os.fspath(s.root) in synced                      # objects/ and tmp/ entries
    assert os.fspath(s.objects_dir) in synced               # the new shard's entry
    assert os.fspath(s.path_for(h).parent) in synced        # the rename into the shard


# ---- review fixes: sweep_tmp only removes its own staging files ---------------------------------

def test_sweep_tmp_leaves_foreign_files_and_folders(tmp_path):
    s = store_at(tmp_path)
    ours = s.tmp_dir / "abc.part"
    ours.write_text("x")
    theirs = s.tmp_dir / "notes.txt"
    theirs.write_text("keep me")
    folder = s.tmp_dir / "subdir.part"
    folder.mkdir()
    assert s.sweep_tmp() == 1
    assert not ours.exists() and theirs.exists() and folder.exists()


# ---- review fixes: quarantine cannot move a good object ----------------------------------------

def test_quarantine_leaves_a_valid_object_in_place(tmp_path):
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    assert s.quarantine(h) is None          # it re-verifies first
    assert s.read(h) == DATA
    assert quarantined(s) == []
    moved = s.quarantine(h, force=True)     # explicit override still works
    assert moved is not None and not s.exists(h)


def test_quarantine_does_not_clobber_a_concurrent_valid_replacement(tmp_path, monkeypatch):
    """Between the rename-away and the put-back, another writer stores the good
    object. Putting back must not overwrite it, and nothing valid is lost."""
    s = store_at(tmp_path)
    h = s.put_bytes(DATA)
    # Make the object look bad to quarantine's first look by checking a copy that is valid:
    # emulate "valid after being moved" and "a writer already restored the target".
    real_link = os.link

    def racing_link(src, dst):
        AssetStore(tmp_path / "assets").put_bytes(DATA)   # the competing writer finishes first
        return real_link(src, dst)                        # now raises FileExistsError

    monkeypatch.setattr(asset_module.os, "link", racing_link)
    assert s.quarantine(h) is None
    monkeypatch.undo()
    assert s.read(h) == DATA
    assert quarantined(s) == []             # our redundant, verified duplicate was dropped
