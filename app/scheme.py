"""Colour-scheme generator: one primary colour in, a complete, readable palette out.

``app/palette.py`` turns a background (plus optional accent / text / secondary) into the colours
every window uses and keeps them readable. This module sits one step earlier: it *chooses* those
inputs from a single **primary** colour with the usual colour-wheel harmonies, so a theme can be
made by picking one colour and a look instead of six colours by hand.

* **Harmony**: where the secondary accent sits on the colour wheel relative to the primary
  (complementary, analogous, triadic, split-complementary, square, monochromatic).
* **Style**: how the colours are toned. "As picked" keeps the primary exactly as chosen and only
  tints the background with it; Pastel, Vivid, Muted and Deep re-tone the primary, the
  secondary and the background.
* **Mode**: a dark or a light background.

Pure Python (no Qt). Every result goes through ``derive_palette`` so text, accent and secondary
are always readable on the background.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from app.palette import (
    ACCENT_CONTRAST,
    _from_hls,
    _hls,
    derive_palette,
    ensure_contrast,
    parse_color,
    to_hex,
)

# (key, label, hue offset of the secondary accent in degrees, one-line help)
HARMONIES: List[Tuple[str, str, float, str]] = [
    ("complementary", "Complementary", 180.0, "The opposite colour: the strongest contrast."),
    ("analogous", "Analogous", 30.0, "A neighbouring colour: calm and cohesive."),
    ("triadic", "Triadic", 120.0, "A third of the wheel away: lively but balanced."),
    ("split", "Split-complementary", 150.0, "Next to the opposite: contrast, less harsh."),
    ("square", "Square", 90.0, "A quarter turn: four evenly spaced hues."),
    ("mono", "Monochromatic", 0.0, "One hue, a lighter or deeper shade."),
]
HARMONY_KEYS = [h[0] for h in HARMONIES]


@dataclass(frozen=True)
class Style:
    label: str
    keep_primary: bool     # use the picked colour as it is (else re-tone its saturation / lightness)
    bg_sat: float          # how strongly the background is tinted with the primary hue
    bg_l_dark: float
    bg_l_light: float
    sat: float             # accent saturation when re-toned
    l_dark: float          # accent lightness on a dark / light background when re-toned
    l_light: float


STYLES: Dict[str, Style] = {
    "picked": Style("As picked", True, 0.14, 0.15, 0.97, 0.0, 0.0, 0.0),
    "pastel": Style("Pastel", False, 0.45, 0.22, 0.94, 0.62, 0.80, 0.46),
    "vivid": Style("Vivid", False, 0.30, 0.14, 0.96, 0.95, 0.58, 0.42),
    "muted": Style("Muted", False, 0.06, 0.17, 0.96, 0.30, 0.66, 0.38),
    "deep": Style("Deep", False, 0.55, 0.11, 0.88, 0.80, 0.62, 0.36),
}
STYLE_KEYS = list(STYLES)
MODES = ("dark", "light")


def harmony_label(key: str) -> str:
    return next((h[1] for h in HARMONIES if h[0] == key), key)


def generate(
    primary: str,
    harmony: str = "complementary",
    style: str = "picked",
    mode: str = "dark",
    *,
    secondary: Optional[str] = None,
    name: str = "",
) -> Dict[str, str]:
    """The complete palette (same keys as ``derive_palette``, plus ``secondary_accent``) for
    ``primary`` with the chosen harmony, style and mode. ``secondary`` replaces the
    harmony's choice when given (a hand-picked second colour)."""
    st = STYLES.get(style, STYLES["picked"])
    dark = mode != "light"
    h, l, s = _hls(parse_color(primary, default=(76, 159, 254)))

    bg = _from_hls(h, st.bg_l_dark if dark else st.bg_l_light, st.bg_sat)
    if st.keep_primary:
        acc_s, acc_l = s, l
    else:
        acc_s, acc_l = st.sat, (st.l_dark if dark else st.l_light)
    accent = _from_hls(h, acc_l, acc_s)
    if st.keep_primary:
        accent = parse_color(primary, default=accent)

    if secondary:
        sec = parse_color(secondary, default=accent)
    else:
        offset = next((o for k, _lbl, o, _help in HARMONIES if k == harmony), 180.0)
        if offset == 0.0:                                   # monochromatic: same hue, another shade
            shift = -0.16 if acc_l > 0.5 else 0.16
            sec = _from_hls(h, acc_l + shift, acc_s * 0.85)
        else:
            sec = _from_hls(h + offset / 360.0, acc_l, acc_s)
    sec = ensure_contrast(sec, bg, ACCENT_CONTRAST)

    label = name or f"{harmony_label(harmony)} {STYLES[style].label if style in STYLES else ''}".strip()
    return derive_palette(to_hex(bg), accent=to_hex(accent), secondary=to_hex(sec), name=label)


def variants(primary: str, style: str = "picked", mode: str = "dark") -> List[Tuple[str, str, Dict[str, str]]]:
    """``(harmony key, label, palette)`` for every harmony, for a gallery of choices."""
    return [(key, label, generate(primary, key, style, mode)) for key, label, _o, _h in HARMONIES]


def random_primary(rng: Optional[random.Random] = None) -> str:
    """A pleasant random primary colour (any hue, mid saturation and lightness)."""
    rng = rng or random.Random()
    return to_hex(_from_hls(rng.random(), rng.uniform(0.45, 0.58), rng.uniform(0.55, 0.85)))
