"""Pure-Python test of the empty-matrix-cell scan (no engine needed)."""
import pytest

from equations.wysiwyg.model import _scan_array


def scan(body):
    out = set()
    _scan_array(body, 0, len(body), out)
    return sorted(out)


@pytest.mark.parametrize("body,expected", [
    ("a&b", []),
    ("&", [0, 1]),
    ("a&", [2]),
    ("a&\\\\c&", [2, 6]),
    ("a&b\\\\c&d", []),
    ("&\\\\&", [0, 1, 3, 4]),
    ("{a&b}&c", []),                   # & inside braces is not a separator
    ("a \\& b&", [7]),              # escaped ampersand
    ("", [0]),
])
def test_scan_array(body, expected):
    assert scan(body) == expected
