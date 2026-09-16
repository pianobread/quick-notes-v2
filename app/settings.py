"""Application settings: load/save/validate.

Kept deliberately small (spec section 7: "minimal customization").
Stored as JSON rather than in SQLite since settings are simple key/value
configuration, not note data.
"""
from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class Settings:
    # Global shortcuts (parsed by shortcuts/global_shortcut.py)
    shortcut_new_note: str = "Ctrl+Alt+N"
    # Field name kept as-is for settings.json backwards compatibility, but
    # this is now a pure show/hide toggle for the window (see
    # app.application.handle_toggle_window_shortcut) - it never switches
    # to a different note anymore.
    shortcut_previous_note: str = "Ctrl+Alt+P"

    # "Move window" shortcuts - lets the window be repositioned without a
    # mouse (e.g. to peek at whatever is underneath it). These are LOCAL
    # shortcuts (only active while Quick Notes itself has focus - see
    # ui/main_window.py's _create_move_shortcuts), not global/system-wide
    # hotkeys like the two above: Win+Arrow combos are frequently already
    # claimed system-wide by the shell's own window-snap handling or other
    # utilities, so registering them globally kept failing with a spurious
    # "already used by another application" error. An empty string here is
    # a valid, deliberate "disabled" state rather than falling back to a
    # default (unlike the two shortcuts above).
    # "Meta" is Qt's portable name for the Windows/Super key (QKeySequence
    # doesn't understand the string "Win").
    shortcut_move_up: str = "Meta+Up"
    shortcut_move_down: str = "Meta+Down"
    shortcut_move_left: str = "Meta+Left"
    shortcut_move_right: str = "Meta+Right"
    window_move_step: int = 40  # pixels moved per key press

    # Window
    window_opacity: float = 0.92
    window_width: int = 420
    window_height: int = 480
    corner_radius: int = 10

    # Appearance
    appearance_mode: str = "system"  # "system" | "dark" | "light" | preset name
    background_style: str = "solid"   # "solid" | "acrylic" | "mica"
    text_size: int = 13
    editor_font: str = "Segoe UI"
    # These override the preset palette ONLY when explicitly set by the user.
    # Empty string means "use whatever the preset says".
    background_color: str = ""
    text_color: str = ""
    accent_color: str = ""
    # Equation appearance overrides. Empty color means "match the theme's
    # text color", same convention as the overrides above.
    equation_font_size: int = 16
    equation_color: str = ""
    custom_presets: Dict[str, Dict[str, str]] = dataclasses.field(default_factory=dict)

    def clamped(self) -> "Settings":
        """Return a copy with all values clamped/validated to safe ranges."""
        valid_modes = {"system", "dark", "light", "sepia", "nord"} | set(self.custom_presets.keys())
        valid_styles = {"solid", "acrylic", "mica"}
        return dataclasses.replace(
            self,
            window_opacity=min(max(self.window_opacity, 0.35), 1.0),
            window_width=min(max(self.window_width, 260), 2000),
            window_height=min(max(self.window_height, 200), 2000),
            corner_radius=min(max(self.corner_radius, 0), 40),
            text_size=min(max(self.text_size, 8), 48),
            window_move_step=min(max(self.window_move_step, 5), 500),
            equation_font_size=min(max(self.equation_font_size, 8), 96),
            appearance_mode=self.appearance_mode
            if self.appearance_mode in valid_modes
            else "system",
            background_style=self.background_style
            if self.background_style in valid_styles
            else "solid",
        )


DEFAULT_PRESETS: Dict[str, Dict[str, str]] = {
    "dark": {
        "name": "Dark",
        "background_color": "#1e1e1e",
        "text_color": "#f0f0f0",
        "secondary_background": "#2d2d2d",
        "border_color": "#3e3e3e",
        "accent_color": "#4c9ffe",
        "hover_bg": "rgba(255, 255, 255, 30)",
        "checked_bg": "rgba(76, 159, 254, 80)",
        "checked_border": "#4c9ffe",
        "selection_bg": "rgba(76, 159, 254, 90)",
    },
    "light": {
        "name": "Light",
        "background_color": "#ffffff",
        "text_color": "#202124",
        "secondary_background": "#f1f3f4",
        "border_color": "#dadce0",
        "accent_color": "#1a73e8",
        "hover_bg": "rgba(0, 0, 0, 20)",
        "checked_bg": "rgba(26, 115, 232, 50)",
        "checked_border": "#1a73e8",
        "selection_bg": "rgba(26, 115, 232, 70)",
    },
    "sepia": {
        "name": "Sepia",
        "background_color": "#fbf0d9",
        "text_color": "#433422",
        "secondary_background": "#ebdcc0",
        "border_color": "#d6c39f",
        "accent_color": "#9b682e",
        "hover_bg": "rgba(67, 52, 34, 25)",
        "checked_bg": "rgba(155, 104, 46, 60)",
        "checked_border": "#9b682e",
        "selection_bg": "rgba(155, 104, 46, 70)",
    },
    "nord": {
        "name": "Nord",
        "background_color": "#2e3440",
        "text_color": "#eceff4",
        "secondary_background": "#3b4252",
        "border_color": "#4c566a",
        "accent_color": "#88c0d0",
        "hover_bg": "rgba(236, 239, 244, 30)",
        "checked_bg": "rgba(136, 192, 208, 80)",
        "checked_border": "#88c0d0",
        "selection_bg": "rgba(136, 192, 208, 90)",
    },
}

DARK_THEME = DEFAULT_PRESETS["dark"]
LIGHT_THEME = DEFAULT_PRESETS["light"]

# "system" isn't a palette itself (it resolves to dark/light), but it still
# needs to be reserved since it's a real entry in the appearance dropdown.
RESERVED_PRESET_KEYS = {"system"} | set(DEFAULT_PRESETS.keys())


def get_system_accent_color() -> Optional[str]:
    """Return the Windows DWM accent colour as a '#rrggbb' hex string, or None."""
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\DWM",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "ColorizationColor")
            # Value is AABBGGRR packed as a 32-bit DWORD
            abgr = int(value) & 0xFFFFFFFF
            r = (abgr) & 0xFF
            g = (abgr >> 8) & 0xFF
            b = (abgr >> 16) & 0xFF
            return f"#{r:02x}{g:02x}{b:02x}"
    except Exception:
        return None


def _make_rgba(hex_color: str, alpha: int) -> str:
    """Convert '#rrggbb' + alpha (0-255) to 'rgba(r, g, b, alpha)' string."""
    try:
        h = hex_color.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return f"rgba({r}, {g}, {b}, {alpha})"
    except Exception:
        return f"rgba(128, 128, 128, {alpha})"


def resolve_theme_palette(
    appearance_mode: str,
    is_dark_system: bool = True,
    custom_presets: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, str]:
    mode = (appearance_mode or "system").lower()
    # Custom presets are merged in *underneath* the built-ins: a custom
    # preset that happens to reuse a reserved key (e.g. a user names one
    # "Dark") must never shadow the real built-in preset of that name.
    # Settings-window preset creation already avoids reserved keys going
    # forward; this is just a safety net for older saved settings.
    all_presets: Dict[str, Dict[str, str]] = dict(custom_presets) if custom_presets else {}
    all_presets.update(DEFAULT_PRESETS)

    if mode == "system":
        return all_presets["dark"].copy() if is_dark_system else all_presets["light"].copy()

    if mode in all_presets:
        return all_presets[mode].copy()

    return all_presets["dark"].copy() if is_dark_system else all_presets["light"].copy()


def resolve_theme(settings: Settings, is_dark_system: bool = True) -> Dict[str, str]:
    """Return a fully resolved colour palette for the given settings.

    User-stored colour overrides (background_color / text_color / accent_color)
    are applied ONLY when they are non-empty (i.e. the user explicitly changed
    them).  When appearance_mode == "system" and no accent override is stored,
    we attempt to read the Windows DWM accent colour so the UI matches the OS.
    """
    palette = resolve_theme_palette(
        settings.appearance_mode, is_dark_system, settings.custom_presets
    )

    # --- background override (explicit only) ---
    if settings.background_color:
        palette["background_color"] = settings.background_color

    # --- text override (explicit only) ---
    if settings.text_color:
        palette["text_color"] = settings.text_color

    # --- accent: user override > system DWM colour > preset default ---
    if settings.accent_color:
        accent = settings.accent_color
    elif settings.appearance_mode == "system":
        accent = get_system_accent_color() or palette["accent_color"]
    else:
        accent = palette["accent_color"]

    palette["accent_color"] = accent
    # Keep dependent colours consistent with the resolved accent
    palette["checked_bg"] = _make_rgba(accent, 80)
    palette["checked_border"] = accent
    palette["selection_bg"] = _make_rgba(accent, 90)

    return palette



DEFAULTS = Settings()


class SettingsManager:
    def __init__(self, settings_path: Path):
        self._path = settings_path
        self._settings = DEFAULTS

    @property
    def settings(self) -> Settings:
        return self._settings

    def load(self) -> Settings:
        if not self._path.exists():
            self._settings = DEFAULTS
            return self._settings

        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("settings file did not contain a JSON object")
            known_fields = {f.name for f in dataclasses.fields(Settings)}
            filtered: Dict[str, Any] = {k: v for k, v in raw.items() if k in known_fields}
            merged = {**dataclasses.asdict(DEFAULTS), **filtered}
            self._settings = Settings(**merged).clamped()
        except (json.JSONDecodeError, ValueError, TypeError, OSError) as exc:
            logger.warning("Could not read settings (%s); using defaults.", exc)
            self._settings = DEFAULTS

        return self._settings

    def save(self, settings: Settings) -> None:
        settings = settings.clamped()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._path.with_suffix(".tmp")
            tmp_path.write_text(
                json.dumps(dataclasses.asdict(settings), indent=2), encoding="utf-8"
            )
            tmp_path.replace(self._path)  # atomic on the same filesystem
            self._settings = settings
        except OSError:
            logger.exception("Failed to save settings")
            raise
