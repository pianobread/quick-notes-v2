"""Colour palette generator: from a background (and optionally an accent and a text colour)
to the full set of colours the app's windows use.

Why this exists. The old approach copied one of four hand-made presets and let the user
override single colours on top. Overriding only the background left the panels, borders and
hover colours of the *old* preset in place, so a pale background kept a dark panel colour and
white-ish text, and a custom theme meant picking six colours by hand.

Here every colour is derived from the background in HLS space and checked with the WCAG
contrast ratio:

* **text**: kept if it is readable on the background (4.5 : 1), otherwise nudged lighter or
  darker (same hue) until it is; with no text colour given, a near-neutral tint of the
  background's hue.
* **secondary_background** (panels, buttons) and **border_color**: the background moved a
  fixed lightness step towards the text side, so they stay related to it and always visible.
* **accent**: kept if it stands out from the background (3 : 1, UI components), otherwise
  moved along its lightness; with none given, a clear colour chosen from the background's hue
  (blue when the background is grey) and tuned to 4.5 : 1 so links are readable.
* **hover / checked / selection** fills are the text and accent colours at fixed alphas.

Pure Python (no Qt), so it can be unit-tested anywhere and used by ``app/settings.py``.
"""
from __future__ import annotations

import colorsys
import re
from typing import Dict, Optional, Tuple

RGB = Tuple[int, int, int]

TEXT_CONTRAST = 4.5          # body text (WCAG AA)
ACCENT_CONTRAST = 3.0        # an accent the user chose: must at least be visible
AUTO_ACCENT_CONTRAST = 4.5   # an accent we choose: also used for link text
_DARK_LUMINANCE = 0.179      # below this, white text beats black text

_HEX_RE = re.compile(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})")
_RGBA_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")


# ---- colour maths ---------------------------------------------------------------------
def parse_color(value: str, default: RGB = (30, 30, 30)) -> RGB:
    """``#rrggbb``, ``#rgb`` or ``rgb[a](r, g, b[, a])`` as ``(r, g, b)``; ``default`` if unreadable."""
    text = str(value or "").strip()
    m = _HEX_RE.fullmatch(text)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = _RGBA_RE.match(text)
    if m:
        return tuple(min(255, int(m.group(i))) for i in (1, 2, 3))      # type: ignore[return-value]
    return default


def to_hex(rgb: RGB) -> str:
    r, g, b = (max(0, min(255, int(round(c)))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def rgba(rgb: RGB, alpha: int) -> str:
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {int(alpha)})"


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb: RGB) -> float:
    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: RGB, b: RGB) -> float:
    """WCAG contrast ratio, 1 (same) to 21 (black on white)."""
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def is_dark(rgb: RGB) -> bool:
    return luminance(rgb) < _DARK_LUMINANCE


def _hls(rgb: RGB) -> Tuple[float, float, float]:
    return colorsys.rgb_to_hls(*(c / 255.0 for c in rgb))


def _from_hls(h: float, l: float, s: float) -> RGB:
    r, g, b = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return round(r * 255), round(g * 255), round(b * 255)


def _with_lightness(rgb: RGB, lightness: float) -> RGB:
    h, _l, s = _hls(rgb)
    return _from_hls(h, lightness, s)


def ensure_contrast(color: RGB, against: RGB, minimum: float) -> RGB:
    """``color`` itself if it already reaches ``minimum`` against ``against``; otherwise the
    same hue and saturation, moved lighter or darker (whichever direction can reach it) in
    small steps until it does. Black or white if nothing in between can."""
    if contrast(color, against) >= minimum:
        return color
    h, l, s = _hls(color)
    # Go away from the background: lighter on a dark one, darker on a light one.
    direction = 1.0 if is_dark(against) else -1.0
    for step in range(1, 101):
        candidate = _from_hls(h, l + direction * step * 0.01, s)
        if contrast(candidate, against) >= minimum:
            return candidate
        if not 0.0 < l + direction * step * 0.01 < 1.0:
            break
    # The preferred direction ran out (a mid-grey background): try the other one.
    for step in range(1, 101):
        candidate = _from_hls(h, l - direction * step * 0.01, s)
        if contrast(candidate, against) >= minimum:
            return candidate
        if not 0.0 < l - direction * step * 0.01 < 1.0:
            break
    white, black = (255, 255, 255), (0, 0, 0)
    return white if contrast(white, against) >= contrast(black, against) else black


# ---- the generator ----------------------------------------------------------------------
def auto_text(background: RGB) -> RGB:
    """A readable text colour for ``background``: a faint tint of its hue, 7 : 1 or better."""
    h, _l, s = _hls(background)
    dark = is_dark(background)
    start = _from_hls(h, 0.94 if dark else 0.12, min(s, 0.25) * 0.6)
    return ensure_contrast(start, background, 7.0)


def fix_text(text: RGB, background: RGB) -> RGB:
    """``text`` if readable on ``background``. A colour that is only a little too faint is
    nudged to 4.5 : 1 (the user's hue is kept); one that is plainly wrong for this background
    (light text left over from a dark theme, say) is replaced by ``auto_text``."""
    ratio = contrast(text, background)
    if ratio >= TEXT_CONTRAST:
        return text
    if ratio < 3.0:
        return auto_text(background)
    return ensure_contrast(text, background, TEXT_CONTRAST)


def auto_accent(background: RGB) -> RGB:
    """A clear accent for ``background``: blue on a grey one, otherwise a hue well away from the
    background's own, tuned to be readable as link text."""
    h, _l, s = _hls(background)
    hue = 212 / 360 if s < 0.12 else h + 0.5
    base = _from_hls(hue, 0.6 if is_dark(background) else 0.4, 0.72)
    return ensure_contrast(base, background, AUTO_ACCENT_CONTRAST)


def derive_palette(
    background: str,
    accent: Optional[str] = None,
    text: Optional[str] = None,
    *,
    name: str = "",
    secondary: Optional[str] = None,
) -> Dict[str, str]:
    """The complete palette (the keys of ``DEFAULT_PRESETS`` in ``app/settings.py``) for
    ``background``, with ``accent`` and ``text`` used when given (and readable) and
    generated otherwise.

    ``secondary`` is an optional second accent (a harmony partner of the accent, see
    ``app/scheme.py``). When given, it colours text selection and the "on" state of toggle
    buttons, and is stored as ``secondary_accent``; the accent keeps buttons, focus and links."""
    bg = parse_color(background)
    h, l, s = _hls(bg)
    dark = is_dark(bg)

    fg = parse_color(text, default=(-1, -1, -1)) if text else None
    if fg is None or fg[0] < 0:
        fg = auto_text(bg)
    else:
        fg = fix_text(fg, bg)

    if accent:
        acc = parse_color(accent, default=(-1, -1, -1))
        acc = auto_accent(bg) if acc[0] < 0 else ensure_contrast(acc, bg, ACCENT_CONTRAST)
    else:
        acc = auto_accent(bg)

    # Panels and borders: a step from the background towards the text colour, so they stay
    # visible on any background (there is always room: the text side is the far side).
    toward = 1.0 if dark else -1.0
    muted = min(s, 0.35)                     # a saturated background gives a calmer panel
    panel = _from_hls(h, l + toward * 0.06, muted)
    if contrast(fg, panel) < TEXT_CONTRAST:
        # A mid-tone background: stepping towards the text would eat its contrast, so the
        # panel goes the other way (the text stays readable on it).
        toward = -toward
        panel = _from_hls(h, l + toward * 0.06, muted)
    border = _from_hls(h, l + toward * 0.13, muted * 0.8)

    sec = None
    if secondary:
        parsed = parse_color(secondary, default=(-1, -1, -1))
        if parsed[0] >= 0:
            sec = ensure_contrast(parsed, bg, ACCENT_CONTRAST)
    tone = sec if sec is not None else acc            # colour of selection and "on" toggles

    palette = {
        "name": name or "Custom",
        "background_color": to_hex(bg),
        "text_color": to_hex(fg),
        "secondary_background": to_hex(panel),
        "border_color": to_hex(border),
        "accent_color": to_hex(acc),
        "hover_bg": rgba(fg, 30 if dark else 22),
        "checked_bg": rgba(tone, 80),
        "checked_border": to_hex(tone),
        "selection_bg": rgba(tone, 90),
    }
    if sec is not None:
        palette["secondary_accent"] = to_hex(sec)
    return palette


def derived_keys() -> Tuple[str, ...]:
    """The palette keys ``derive_palette`` computes from the background, accent and text."""
    return ("secondary_background", "border_color", "hover_bg", "checked_bg", "checked_border", "selection_bg")
