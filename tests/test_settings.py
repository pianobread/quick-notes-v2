import json

from app.settings import (
    DEFAULT_PRESETS,
    RESERVED_PRESET_KEYS,
    Settings,
    SettingsManager,
    resolve_theme_palette,
)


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


def test_equation_font_size_and_move_step_are_clamped():
    too_small = Settings(equation_font_size=1, window_move_step=0).clamped()
    assert too_small.equation_font_size == 8
    assert too_small.window_move_step == 5

    too_big = Settings(equation_font_size=999, window_move_step=99999).clamped()
    assert too_big.equation_font_size == 96
    assert too_big.window_move_step == 500


def test_custom_preset_cannot_shadow_a_builtin_preset():
    # A custom preset that happens to reuse a reserved key (e.g. a user
    # names one "Dark") must never override the real built-in preset of
    # that name - the built-ins always win.
    fake_dark = {**DEFAULT_PRESETS["dark"], "background_color": "#ff00ff"}
    resolved = resolve_theme_palette("dark", True, {"dark": fake_dark})
    assert resolved["background_color"] == DEFAULT_PRESETS["dark"]["background_color"]
    assert resolved["background_color"] != "#ff00ff"


def test_reserved_preset_keys_cover_all_builtins_and_system():
    assert RESERVED_PRESET_KEYS == {"system", *DEFAULT_PRESETS.keys()}
