import json

from app.settings import Settings, SettingsManager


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
