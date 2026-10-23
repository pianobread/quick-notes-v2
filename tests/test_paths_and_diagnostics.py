import json
import logging

from utils import diagnostics, paths


def test_default_profile_is_prod(monkeypatch):
    monkeypatch.delenv(paths.PROFILE_ENV, raising=False)
    assert paths.get_profile() == "prod"


def test_profile_is_sanitised(monkeypatch):
    monkeypatch.setenv(paths.PROFILE_ENV, "../Dev Env!")
    assert paths.get_profile() == "devenv"


def test_default_layout_lives_in_the_user_profile_not_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(paths.PROFILE_ENV, raising=False)
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    profile = tmp_path / "QuickNotes" / "profiles" / "prod"
    assert paths.get_app_data_dir() == profile
    assert paths.get_database_path() == profile / "db" / "notes.db"
    assert paths.get_settings_path() == profile / "config" / "settings.json"
    assert paths.get_log_path() == profile / "logs" / "quicknotes.log"
    assert paths.get_backups_dir() == profile / "backups"
    assert "AppData" not in paths.get_database_path().relative_to(tmp_path).parts


def test_dev_profile_is_a_separate_store_with_its_own_lock(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv(paths.PROFILE_ENV, "prod")
    prod = (paths.get_database_path(), paths.get_instance_lock_path(), paths.get_settings_path())
    monkeypatch.setenv(paths.PROFILE_ENV, "dev")
    dev = (paths.get_database_path(), paths.get_instance_lock_path(), paths.get_settings_path())
    assert all(a != b for a, b in zip(prod, dev))


def test_root_json_moves_the_whole_root(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(paths.PROFILE_ENV, raising=False)
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    elsewhere = tmp_path / "bigdisk" / "qn"
    (tmp_path / "QuickNotes").mkdir()
    (tmp_path / "QuickNotes" / "root.json").write_text('{"root": %s}' % __import__("json").dumps(str(elsewhere)))
    assert paths.get_database_path() == elsewhere / "profiles" / "prod" / "db" / "notes.db"


def test_bad_root_json_is_ignored(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.delenv(paths.PROFILE_ENV, raising=False)
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "QuickNotes").mkdir()
    (tmp_path / "QuickNotes" / "root.json").write_text("{not json")
    assert paths.get_app_data_dir() == tmp_path / "QuickNotes" / "profiles" / "prod"


def test_explicit_data_dir_wins(monkeypatch, tmp_path):
    target = tmp_path / "explicit"
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(target))
    monkeypatch.setenv(paths.PROFILE_ENV, "dev")
    assert paths.get_app_data_dir() == target
    assert paths.get_database_path() == target / "db" / "notes.db"
    assert paths.get_settings_path() == target / "config" / "settings.json"


def test_startup_info_reports_the_facts(monkeypatch, tmp_path):
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    info = diagnostics.collect_startup_info()
    for key in ("run_mode", "profile", "executable", "data_dir", "data_dir_probe",
                "database", "settings", "package_identity", "sqlite", "cwd"):
        assert key in info
    assert info["data_dir"] == str(tmp_path)
    assert info["data_dir_probe"]["redirected"] is False
    assert not list(tmp_path.glob(".probe-*"))


def test_log_startup_info_writes_diagnostics_file(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    with caplog.at_level(logging.INFO):
        info = diagnostics.log_startup_info()
    assert info
    assert any("STARTUP" in r.getMessage() for r in caplog.records)
    assert json.loads((tmp_path / "diagnostics.json").read_text())["data_dir"] == str(tmp_path)


def test_startup_info_flags_truncated_database(monkeypatch, tmp_path):
    from storage.database import Database
    from storage.notes_repository import NotesRepository

    monkeypatch.setenv(paths.DATA_DIR_ENV, str(tmp_path))
    db = Database(tmp_path / "db" / "notes.db")
    db.connect()
    repo = NotesRepository(db)
    for i in range(60):
        repo.create("<p>" + "x" * 900 + "</p>", f"n{i}")
    db.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    with open(tmp_path / "db" / "notes.db", "r+b") as handle:
        handle.truncate(16384)
    info = diagnostics.collect_startup_info()
    assert info["database_file_report"]["truncated"] is True
