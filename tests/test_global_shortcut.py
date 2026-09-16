import pytest

from shortcuts.global_shortcut import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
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
