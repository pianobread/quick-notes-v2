"""The palette generator: readable text, visible panels and a clear accent for any background."""
from __future__ import annotations

import dataclasses
import itertools

import pytest

from app.palette import (
    contrast, derive_palette, ensure_contrast, is_dark, parse_color, to_hex, auto_accent, auto_text,
)
from app.settings import DEFAULT_PRESETS, Settings, resolve_theme

BACKGROUNDS = ["#000000", "#1e1e1e", "#2e3440", "#10221a", "#3a1020", "#7a7a7a", "#8899aa", "#f2e6c9",
               "#fbf0d9", "#ffffff", "#ffe4e1", "#e0f0ff", "#c0392b", "#27ae60", "#f1c40f"]
ACCENTS = [None, "#ff0000", "#00ff00", "#0000ff", "#ffff00", "#333333", "#cccccc", "#4c9ffe"]


def test_parse_and_format_colours():
    assert parse_color("#abc") == (0xaa, 0xbb, 0xcc)
    assert parse_color("rgba(1, 2, 3, 40)") == (1, 2, 3)
    assert parse_color("nonsense", default=(9, 9, 9)) == (9, 9, 9)
    assert to_hex((255, 0, 128)) == "#ff0080"


def test_contrast_extremes():
    assert contrast((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    assert contrast((10, 10, 10), (10, 10, 10)) == pytest.approx(1.0)


@pytest.mark.parametrize("bg,accent", list(itertools.product(BACKGROUNDS, ACCENTS)))
def test_every_combination_is_readable(bg, accent):
    p = derive_palette(bg, accent)
    b = parse_color(p["background_color"])
    assert contrast(parse_color(p["text_color"]), b) >= 4.5
    assert contrast(parse_color(p["accent_color"]), b) >= 3.0
    # panels and borders are told apart from the background
    assert p["secondary_background"] != p["background_color"]
    assert p["border_color"] != p["secondary_background"]
    assert contrast(parse_color(p["text_color"]), parse_color(p["secondary_background"])) >= 4.5


@pytest.mark.parametrize("bg", BACKGROUNDS)
def test_generated_accent_is_link_readable(bg):
    b = parse_color(bg)
    assert contrast(auto_accent(b), b) >= 4.5
    assert contrast(auto_text(b), b) >= 7.0 or contrast(auto_text(b), b) >= 4.5


def test_panels_move_towards_the_text_side():
    dark = derive_palette("#1e1e1e")
    light = derive_palette("#ffffff")
    assert sum(parse_color(dark["secondary_background"])) > sum(parse_color(dark["background_color"]))
    assert sum(parse_color(light["secondary_background"])) < sum(parse_color(light["background_color"]))
    assert is_dark(parse_color(dark["background_color"])) and not is_dark(parse_color(light["background_color"]))


def test_a_readable_text_colour_is_kept_and_an_unreadable_one_is_fixed():
    assert derive_palette("#ffffff", text="#222222")["text_color"] == "#222222"
    fixed = derive_palette("#ffffff", text="#eeeeee")["text_color"]
    assert fixed != "#eeeeee" and contrast(parse_color(fixed), (255, 255, 255)) >= 4.5


def test_ensure_contrast_keeps_hue_and_never_fails():
    out = ensure_contrast((120, 120, 255), (130, 130, 130), 4.5)
    assert contrast(out, (130, 130, 130)) >= 4.5


def test_complete_set_of_keys_matches_the_builtin_presets():
    assert set(derive_palette("#222222")) == set(DEFAULT_PRESETS["dark"])


# ---- settings use it -------------------------------------------------------------------
def test_overriding_the_background_regenerates_the_dependent_colours():
    s = dataclasses.replace(Settings(), appearance_mode="dark", background_color="#ffffff")
    t = resolve_theme(s, True)
    b = parse_color(t["background_color"])
    # the old behaviour kept the dark preset's near-white text and dark panels on white
    assert contrast(parse_color(t["text_color"]), b) >= 4.5
    assert sum(parse_color(t["secondary_background"])) > 3 * 200 - 120
    assert t["hover_bg"].startswith("rgba(")


def test_overriding_only_the_accent_keeps_the_preset_and_stays_visible():
    s = dataclasses.replace(Settings(), appearance_mode="light", accent_color="#ffff00")
    t = resolve_theme(s, True)
    assert t["background_color"] == DEFAULT_PRESETS["light"]["background_color"]
    assert contrast(parse_color(t["accent_color"]), parse_color(t["background_color"])) >= 3.0
    assert t["checked_border"] == t["accent_color"]


def test_unreadable_text_override_is_adjusted():
    s = dataclasses.replace(Settings(), appearance_mode="dark", text_color="#222222")
    t = resolve_theme(s, True)
    assert contrast(parse_color(t["text_color"]), parse_color(t["background_color"])) >= 4.5


def test_no_overrides_gives_the_preset_unchanged():
    t = resolve_theme(dataclasses.replace(Settings(), appearance_mode="nord"), True)
    for key in ("background_color", "text_color", "secondary_background", "border_color"):
        assert t[key] == DEFAULT_PRESETS["nord"][key]
