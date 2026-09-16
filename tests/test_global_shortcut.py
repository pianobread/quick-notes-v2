import pytest

from shortcuts.global_shortcut import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    ShortcutParseError,
    parse_shortcut,
)


def test_simple_ctrl_alt_letter():
    modifiers, vk = parse_shortcut("Ctrl+Alt+N")
    assert modifiers == MOD_CONTROL | MOD_ALT
    assert vk == ord("N")


def test_shift_and_function_key():
    modifiers, vk = parse_shortcut("Shift+F5")
    assert modifiers == MOD_SHIFT
    assert vk == 0x74  # F5


def test_digit_key():
    _, vk = parse_shortcut("Ctrl+1")
    assert vk == ord("1")


def test_named_key_space():
    _, vk = parse_shortcut("Ctrl+Space")
    assert vk == 0x20


def test_empty_shortcut_raises():
    with pytest.raises(ShortcutParseError):
        parse_shortcut("")


def test_no_key_raises():
    with pytest.raises(ShortcutParseError):
        parse_shortcut("Ctrl+Alt")


def test_too_many_keys_raises():
    with pytest.raises(ShortcutParseError):
        parse_shortcut("Ctrl+N+P")


def test_win_and_meta_both_map_to_win_modifier():
    # "Meta" is Qt's own portable modifier name for the Windows key (used
    # by QKeySequenceEdit in the settings UI); "Win" is the more intuitive
    # spelling. Both must resolve to the same modifier bit so the
    # move-window shortcuts work regardless of which spelling produced the
    # stored setting string.
    assert parse_shortcut("Win+Up") == (MOD_WIN, 0x26)
    assert parse_shortcut("Meta+Up") == (MOD_WIN, 0x26)
    assert parse_shortcut("Meta+Down") == (MOD_WIN, 0x28)
    assert parse_shortcut("Meta+Left") == (MOD_WIN, 0x25)
    assert parse_shortcut("Meta+Right") == (MOD_WIN, 0x27)
