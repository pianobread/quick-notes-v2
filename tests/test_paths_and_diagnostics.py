import json
import logging

from utils import diagnostics, paths


def test_default_profile_is_prod(monkeypatch):
    monkeypatch.delenv(paths.PROFILE_ENV, raising=False)
    assert paths.get_profile() == "prod"


def test_profile_is_sanitised(monkeypatch):
    monkeypatch.setenv(paths.PROFILE_ENV, "../Dev Env!")
    assert paths.get_profile() == "devenv"


def test_non_prod_profile_gets_its_own_folder(monkeypatch, tmp_path):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)
    monkeypatch.setenv(paths.PROFILE_ENV, "dev")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(paths.Path, "home", classmethod(lambda cls: tmp_path))
    prod = tmp_path / "QuickNotes"
    assert paths.get_app_data_dir() != prod
    assert "dev" in paths.get_app_data_dir().name.lower()


def test_explicit_data_dir_wins(monkeypatch, tmp_path):
    target = tmp_path / "explicit"
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(target))
    monkeypatch.setenv(paths.PROFILE_ENV, "dev")
    assert paths.get_app_data_dir() == target
    assert paths.get_database_path() == target / "notes.db"
    assert paths.get_settings_path() == target / "settings.json"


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
    db = Database(tmp_path / "notes.db")
    db.connect()
    repo = NotesRepository(db)
    for i in range(60):
        repo.create("<p>" + "x" * 900 + "</p>", f"n{i}")
    db.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    with open(tmp_path / "notes.db", "r+b") as handle:
        handle.truncate(16384)
    info = diagnostics.collect_startup_info()
    assert info["database_file_report"]["truncated"] is True
