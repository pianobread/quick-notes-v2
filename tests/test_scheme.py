"""The colour-scheme generator (app/scheme.py): readable, deterministic, complete."""
import random

import pytest

from app import scheme
from app.palette import contrast, derive_palette, parse_color

PRIMARIES = ["#4c9ffe", "#d6336c", "#2f9e44", "#e8590c", "#9c36b5", "#f2c94c", "#808080", "#000000", "#ffffff"]


@pytest.mark.parametrize("primary", PRIMARIES)
@pytest.mark.parametrize("style", scheme.STYLE_KEYS)
@pytest.mark.parametrize("mode", scheme.MODES)
def test_every_combination_is_readable(primary, style, mode):
    for harmony in scheme.HARMONY_KEYS:
        pal = scheme.generate(primary, harmony, style, mode)
        bg = parse_color(pal["background_color"])
        assert contrast(parse_color(pal["text_color"]), bg) >= 4.5
        assert contrast(parse_color(pal["accent_color"]), bg) >= 3.0
        assert contrast(parse_color(pal["secondary_accent"]), bg) >= 3.0


def test_mode_decides_light_or_dark_background():
    dark = parse_color(scheme.generate("#4c9ffe", mode="dark")["background_color"])
    light = parse_color(scheme.generate("#4c9ffe", mode="light")["background_color"])
    assert sum(dark) < 200 < 600 < sum(light)


def test_as_picked_keeps_the_primary_when_readable():
    pal = scheme.generate("#1a73e8", "complementary", "picked", "light")
    assert pal["accent_color"].lower() == "#1a73e8"


def test_complementary_secondary_is_the_opposite_hue():
    import colorsys
    pal = scheme.generate("#e8590c", "complementary", "vivid", "dark")
    h1 = colorsys.rgb_to_hls(*[c / 255 for c in parse_color(pal["accent_color"])])[0]
    h2 = colorsys.rgb_to_hls(*[c / 255 for c in parse_color(pal["secondary_accent"])])[0]
    assert abs(((h2 - h1 + 0.5) % 1.0) - 0.5) < 0.06 or abs(abs(h2 - h1) - 0.5) < 0.06


def test_manual_secondary_wins_over_the_harmony():
    pal = scheme.generate("#4c9ffe", "triadic", "picked", "dark", secondary="#ff8800")
    assert abs(parse_color(pal["secondary_accent"])[0] - 255) < 40


def test_palette_is_complete_and_selection_uses_the_secondary():
    pal = scheme.generate("#4c9ffe", "triadic", "pastel", "light")
    for key in ("background_color", "text_color", "secondary_background", "border_color", "accent_color",
                "hover_bg", "checked_bg", "checked_border", "selection_bg", "secondary_accent"):
        assert pal.get(key)
    assert pal["checked_border"] == pal["secondary_accent"]


def test_a_palette_without_a_secondary_is_unchanged():
    pal = derive_palette("#1e1e1e", accent="#4c9ffe")
    assert "secondary_accent" not in pal
    assert pal["checked_border"] == pal["accent_color"]


def test_variants_cover_every_harmony_and_random_primary_is_valid():
    assert [k for k, _l, _p in scheme.variants("#4c9ffe")] == scheme.HARMONY_KEYS
    assert scheme.random_primary(random.Random(3)).startswith("#")


def test_garbage_input_does_not_crash():
    assert scheme.generate("not-a-colour", "nope", "nope", "nope")["text_color"]
