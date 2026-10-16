import dataclasses
import json

from app.settings import DEFAULTS, Settings, SettingsManager


def test_load_missing_file_returns_defaults(tmp_path):
    manager = SettingsManager(tmp_path / "settings.json")
    settings = manager.load()
    assert settings == Settings()


def test_save_and_reload_round_trip(tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(path)
    custom = Settings(window_opacity=0.75, shortcut_new_note="Ctrl+Shift+N")
    manager.save(custom)

    reloaded_manager = SettingsManager(path)
    reloaded = reloaded_manager.load()
    assert reloaded.window_opacity == 0.75
    assert reloaded.shortcut_new_note == "Ctrl+Shift+N"


def test_corrupted_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{ not valid json", encoding="utf-8")
    manager = SettingsManager(path)
    settings = manager.load()
    assert settings == Settings()


def test_out_of_range_values_are_clamped(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"window_opacity": 5.0, "text_size": 1}), encoding="utf-8")
    manager = SettingsManager(path)
    settings = manager.load()
    assert settings.window_opacity <= 1.0
    assert settings.text_size >= 8


def test_unknown_fields_are_ignored(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"some_future_field": "x", "text_size": 15}), encoding="utf-8")
    manager = SettingsManager(path)
    settings = manager.load()
    assert settings.text_size == 15


def test_unreadable_file_is_preserved_before_fallback(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    manager = SettingsManager(path)
    manager.load()
    kept = list(tmp_path.glob("settings.json.corrupt-*"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "{not json"
    assert manager.source == "defaults" and manager.load_warning


def test_falls_back_to_backup_before_defaults(tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(path)
    manager.save(dataclasses.replace(DEFAULTS, text_size=20))
    manager.save(dataclasses.replace(DEFAULTS, text_size=22))  # makes the .bak
    path.write_text("garbage", encoding="utf-8")
    loaded = SettingsManager(path).load()
    assert loaded.text_size == 20  # the previous good copy
    assert list(tmp_path.glob("settings.json.corrupt-*"))


def test_save_never_overwrites_good_backup_with_bad_file(tmp_path):
    path = tmp_path / "settings.json"
    manager = SettingsManager(path)
    manager.save(dataclasses.replace(DEFAULTS, text_size=20))
    manager.save(dataclasses.replace(DEFAULTS, text_size=21))
    path.write_text("garbage", encoding="utf-8")
    manager.save(dataclasses.replace(DEFAULTS, text_size=22))
    assert json.loads(manager.backup_path.read_text(encoding="utf-8"))["text_size"] == 20


def test_missing_file_gives_fresh_defaults_not_shared_state(tmp_path):
    manager = SettingsManager(tmp_path / "settings.json")
    first = manager.load()
    first.custom_presets["x"] = {"name": "x"}
    assert SettingsManager(tmp_path / "settings.json").load().custom_presets == {}
    assert manager.source == "missing"
