from models.note import derive_display_name


def test_normal_first_line():
    assert derive_display_name("Remember to buy milk\n2 liters\nBread") == "Remember to buy milk"


def test_empty_content():
    assert derive_display_name("") == "Untitled"


def test_blank_first_line():
    assert derive_display_name("\nSecond line has the text") == "Untitled"


def test_whitespace_only_first_line():
    assert derive_display_name("   \nSomething else") == "Untitled"


def test_long_first_line_is_truncated_for_display():
    long_line = "x" * 100
    name = derive_display_name(long_line)
    assert len(name) <= 60
    assert name.endswith("\u2026")


def test_single_line_note():
    assert derive_display_name("Just one line") == "Just one line"
