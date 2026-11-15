"""Application settings: load/save/validate.

Kept deliberately small (spec section 7: "minimal customization").
Stored as JSON rather than in SQLite since settings are simple key/value
configuration, not note data.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.palette import (
    ACCENT_CONTRAST, derive_palette, ensure_contrast, fix_text, is_dark, parse_color, rgba, to_hex,
)

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class Settings:
    # Global shortcuts (parsed by shortcuts/global_shortcut.py)
    shortcut_new_note: str = "Ctrl+Alt+N"
    shortcut_toggle_window: str = "Ctrl+Alt+P"     # show / hide the note window (was shortcut_previous_note)

    # Move-window shortcuts (local, active only when window has focus)
    shortcut_move_up: str = "Meta+Up"
    shortcut_move_down: str = "Meta+Down"
    shortcut_move_left: str = "Meta+Left"
    shortcut_move_right: str = "Meta+Right"
    window_move_step: int = 40

    # Other local shortcuts (active while Quick Notes is focused; empty disables)
    shortcut_toggle_backdrop: str = "Ctrl+Shift+B"   # switch Solid <-> Acrylic
    shortcut_search_notes: str = "Ctrl+K"             # open the note list with the search box focused
    shortcut_equation_mode: str = "Ctrl+Shift+L"      # equation editor: Visual <-> LaTeX
    shortcut_equation_symbols: str = "Ctrl+Shift+S"   # equation editor: show / hide the symbol list
    shortcut_toggle_highlights: str = "Ctrl+Shift+H"  # note classifier highlights on / off

    # Window
    window_opacity: float = 0.92      # background alpha of the *Solid* style
    acrylic_opacity: float = 0.45     # tint alpha of the *Acrylic* style (each style keeps its own level)
    window_width: int = 420
    window_height: int = 480
    window_x: Optional[int] = None        # last position of the note window (None = let the system place it)
    window_y: Optional[int] = None
    corner_radius: int = 10
    backdrop_tint: float = 0.55       # Acrylic: how strongly the window colour tints the blur (0-1)

    # Appearance
    appearance_mode: str = "system"  # "system" | "dark" | "light" | preset name
    background_style: str = "solid"   # "solid" | "acrylic" | "mica"
    text_size: int = 13
    editor_font: str = "Segoe UI"
    background_color: str = ""
    text_color: str = ""
    accent_color: str = ""

    # Equation appearance overrides
    equation_font_size: int = 16
    equation_color: str = ""
    # Equation editor: symbol-list favourites (None = the defaults), last mode, list visible
    equation_favorites: Optional[List[Dict[str, str]]] = None
    # The user's own LaTeX templates: [{"name", "latex", "alias"}] (see equations/wysiwyg/catalog.py)
    equation_templates: List[Dict[str, str]] = dataclasses.field(default_factory=list)
    equation_last_mode: str = "visual"       # "visual" | "text"
    equation_palette_open: bool = True
    equation_panel_offset: Optional[List[int]] = None   # [dx, dy] of the moved side panel from the note's top-left (None: docked)
    equation_inline_editing: bool = True     # click an equation to edit it where it sits (off: the window only)
    # Equation editor window: size with / without the symbol list, section collapse state
    equation_dialog_size: Optional[List[int]] = None          # [w, h] with the symbol list shown
    equation_dialog_size_compact: Optional[List[int]] = None  # [w, h] with it hidden
    equation_fav_collapsed: bool = False
    equation_all_collapsed: bool = False
    latex_paste_mode: str = "auto"          # "auto" convert pasted LaTeX | "ask" (chip) | "never"
    latex_copy_format: str = "dollar"       # how equations are written in copied text: dollar | paren | bare | fenced

    # Note classifier prototype (see classify/): paint-only highlights, never stored
    classifier_enabled: bool = False
    classifier_labels: str = "def,key,act,q,ex,warn"   # comma list of labels to show
    classifier_engine: str = "auto"                     # "auto" | "rules" | "model" | "blocks"

    # PDF export (see pdfexport/)
    pdf_paper: str = "a4"  # "a4" | "a5" | "us-letter" | "us-legal"
    pdf_font_size: float = 11.0  # body text size on the page, in points
    pdf_margin_mm: float = 20.0
    pdf_page_numbers: bool = True

    custom_presets: Dict[str, Dict[str, str]] = dataclasses.field(default_factory=dict)

    def clamped(self) -> "Settings":
        """Return a copy with all values clamped/validated to safe ranges."""
        valid_modes = {"system", "dark", "light", "sepia", "nord"} | set(self.custom_presets.keys())
        valid_styles = {"solid", "acrylic", "mica"}
        valid_papers = {"a4", "a5", "us-letter", "us-legal"}
        return dataclasses.replace(
            self,
            window_opacity=min(max(self.window_opacity, 0.35), 1.0),
            acrylic_opacity=min(max(float(self.acrylic_opacity), 0.05), 1.0),
            window_width=min(max(self.window_width, 260), 2000),
            window_height=min(max(self.window_height, 200), 2000),
            window_x=_clean_coord(self.window_x),
            window_y=_clean_coord(self.window_y),
            corner_radius=min(max(self.corner_radius, 0), 40),
            text_size=min(max(self.text_size, 8), 48),
            window_move_step=min(max(self.window_move_step, 5), 500),
            equation_font_size=min(max(self.equation_font_size, 8), 96),
            pdf_paper=self.pdf_paper if self.pdf_paper in valid_papers else "a4",
            pdf_font_size=min(max(float(self.pdf_font_size), 7.0), 24.0),
            pdf_margin_mm=min(max(float(self.pdf_margin_mm), 5.0), 50.0),
            pdf_page_numbers=bool(self.pdf_page_numbers),
            equation_favorites=_clean_favorites(self.equation_favorites),
            equation_templates=_clean_templates(self.equation_templates),
            equation_last_mode=self.equation_last_mode if self.equation_last_mode in ("visual", "text") else "visual",
            equation_palette_open=bool(self.equation_palette_open),
            equation_panel_offset=_clean_offset(self.equation_panel_offset),
            equation_inline_editing=bool(self.equation_inline_editing),
            equation_dialog_size=_clean_size(self.equation_dialog_size),
            equation_dialog_size_compact=_clean_size(self.equation_dialog_size_compact),
            equation_fav_collapsed=bool(self.equation_fav_collapsed),
            equation_all_collapsed=bool(self.equation_all_collapsed),
            latex_paste_mode=self.latex_paste_mode if self.latex_paste_mode in ("auto", "ask", "never") else "auto",
            latex_copy_format=self.latex_copy_format if self.latex_copy_format in ("dollar", "paren", "bare", "fenced") else "dollar",
            backdrop_tint=min(max(float(self.backdrop_tint), 0.0), 1.0),
            classifier_enabled=bool(self.classifier_enabled),
            classifier_labels=_clean_labels(self.classifier_labels),
            classifier_engine=self.classifier_engine
            if self.classifier_engine in ("auto", "rules", "model", "blocks") else "auto",
            appearance_mode=self.appearance_mode
            if self.appearance_mode in valid_modes
            else "system",
            background_style=self.background_style
            if self.background_style in valid_styles
            else "solid",
        )


def _clean_labels(value) -> str:
    """Keep only known classifier labels, in canonical order (empty string = show none)."""
    from classify.types import LABELS
    try:
        wanted = {part.strip() for part in str(value).split(",")}
    except Exception:  # noqa: BLE001
        wanted = set(LABELS)
    return ",".join(label for label in LABELS if label in wanted)


def _clean_coord(raw: Any) -> Optional[int]:
    """A saved window coordinate, or None. Negative values are valid (second monitor)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return int(min(max(raw, -20000), 20000))


def _clean_size(raw: Any) -> Optional[List[int]]:
    """A saved window size as ``[w, h]`` within sane bounds, or None (use the default)."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None
    try:
        w, h = int(raw[0]), int(raw[1])
    except (TypeError, ValueError):
        return None
    return [min(max(w, 320), 4000), min(max(h, 240), 4000)]


def _clean_offset(raw: Any) -> Optional[List[int]]:
    """A saved panel offset ``[dx, dy]`` within sane bounds, or None (the panel stays docked)."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None
    try:
        dx, dy = int(raw[0]), int(raw[1])
    except (TypeError, ValueError):
        return None
    return [min(max(dx, -8000), 8000), min(max(dy, -8000), 8000)]


def _clean_templates(raw: Any) -> List[Dict[str, str]]:
    """Keep well-formed ``{"name", "latex", "alias"}`` templates (at most 200)."""
    if not isinstance(raw, list):
        return []
    from equations.wysiwyg.catalog import clean_template
    out = [t for t in (clean_template(item) for item in raw) if t is not None]
    return out[:200]


def _clean_favorites(raw: Any) -> Optional[List[Dict[str, str]]]:
    """Keep only well-formed ``{"id": str}`` / ``{"sep": str}`` items (unknown ids are
    dropped later, when the editor loads them)."""
    if not isinstance(raw, list):
        return None
    out: List[Dict[str, str]] = []
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("sep"), str):
            out.append({"sep": item["sep"][:60]})
        elif isinstance(item, dict) and isinstance(item.get("id"), str):
            out.append({"id": item["id"]})
    return out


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
    all_presets: Dict[str, Dict[str, str]] = dict(custom_presets) if custom_presets else {}
    all_presets.update(DEFAULT_PRESETS)

    if mode == "system":
        return all_presets["dark"].copy() if is_dark_system else all_presets["light"].copy()

    if mode in all_presets:
        return all_presets[mode].copy()

    return all_presets["dark"].copy() if is_dark_system else all_presets["light"].copy()


def resolve_theme(settings: Settings, is_dark_system: bool = True) -> Dict[str, str]:
    """Return a fully resolved colour palette for the given settings.

    A colour the user overrides is never dropped into the preset as it is: the colours that
    depend on it (panels, borders, text, hover, selection) are generated again from it with
    ``app/palette.py``, so a pale background does not keep a dark preset's panels and
    near-white text.
    """
    palette = resolve_theme_palette(
        settings.appearance_mode, is_dark_system, settings.custom_presets
    )

    if settings.background_color:
        # New background: the preset's panels, borders and (unless chosen) text no longer
        # fit it, so rebuild them. The preset's accent is kept when it still stands out.
        palette = derive_palette(
            settings.background_color,
            accent=settings.accent_color or palette.get("accent_color"),
            text=settings.text_color or None,
            name=palette.get("name", ""),
            secondary=palette.get("secondary_accent"),
        )
        return palette

    if settings.text_color:
        text = fix_text(parse_color(settings.text_color), parse_color(palette["background_color"]))
        palette["text_color"] = to_hex(text)
        palette["hover_bg"] = rgba(text, 30 if is_dark(parse_color(palette["background_color"])) else 22)

    if settings.accent_color:
        accent = settings.accent_color
    elif settings.appearance_mode == "system":
        accent = get_system_accent_color() or palette["accent_color"]
    else:
        accent = palette["accent_color"]

    accent_rgb = ensure_contrast(parse_color(accent), parse_color(palette["background_color"]), ACCENT_CONTRAST)
    palette["accent_color"] = to_hex(accent_rgb)
    if not palette.get("secondary_accent"):
        # (a theme with a secondary accent keeps its selection / toggle colours from it)
        palette["checked_bg"] = _make_rgba(palette["accent_color"], 80)
        palette["checked_border"] = palette["accent_color"]
        palette["selection_bg"] = _make_rgba(palette["accent_color"], 90)

    return palette


DEFAULTS = Settings()


class SettingsManager:
    """Loads and saves settings without ever silently destroying a file the
    app could not read.

    Load ladder: settings.json -> settings.json.bak -> defaults. An
    unreadable file is copied to ``settings.json.corrupt-<time>`` before
    anything else happens, so a later save cannot erase the evidence.
    """

    def __init__(self, settings_path: Path):
        self._path = settings_path
        self._settings = Settings()
        #: "missing" | "file" | "backup" | "defaults" - where the current
        #: settings came from, for diagnostics.
        self.source = "defaults"
        #: Human-readable note about a fallback that happened on load, if any.
        self.load_warning: Optional[str] = None

    @property
    def path(self) -> Path:
        return self._path

    @property
    def backup_path(self) -> Path:
        return self._path.with_name(self._path.name + ".bak")

    @property
    def settings(self) -> Settings:
        return self._settings

    @staticmethod
    def _parse(path: Path) -> Settings:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("settings file did not contain a JSON object")
        known_fields = {f.name for f in dataclasses.fields(Settings)}
        # One-time migration: the show/hide shortcut used to be called shortcut_previous_note.
        if "shortcut_previous_note" in raw and "shortcut_toggle_window" not in raw:
            raw = {**raw, "shortcut_toggle_window": raw["shortcut_previous_note"]}
        filtered: Dict[str, Any] = {k: v for k, v in raw.items() if k in known_fields}
        merged = {**dataclasses.asdict(DEFAULTS), **filtered}
        return Settings(**merged).clamped()

    def _preserve_unreadable(self) -> Optional[Path]:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        n = 1
        while target.exists():
            n += 1
            target = self._path.with_name(f"{self._path.name}.corrupt-{stamp}-{n}")
        try:
            shutil.copy2(self._path, target)
            return target
        except OSError:
            logger.exception("Could not preserve the unreadable settings file")
            return None

    def load(self) -> Settings:
        self.load_warning = None
        if not self._path.exists():
            self._settings = Settings()
            self.source = "missing"
            return self._settings

        try:
            self._settings = self._parse(self._path)
            self.source = "file"
            return self._settings
        except (json.JSONDecodeError, ValueError, TypeError, OSError) as exc:
            logger.warning("Could not read settings (%s).", exc)
            kept = self._preserve_unreadable()
            reason = f"settings file unreadable ({exc})"
            if kept is not None:
                reason += f"; original kept as {kept.name}"

        if self.backup_path.exists():
            try:
                self._settings = self._parse(self.backup_path)
                self.source = "backup"
                self.load_warning = reason + "; restored the previous good copy"
                logger.warning(self.load_warning)
                return self._settings
            except (json.JSONDecodeError, ValueError, TypeError, OSError) as exc:
                logger.warning("Settings backup is unreadable too (%s).", exc)

        self._settings = Settings()
        self.source = "defaults"
        self.load_warning = reason + "; using defaults"
        logger.warning(self.load_warning)
        return self._settings

    def save(self, settings: Settings) -> None:
        settings = settings.clamped()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._path.with_suffix(".tmp")
            payload = json.dumps(dataclasses.asdict(settings), indent=2)
            with open(tmp_path, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            # Keep the previous good file as .bak, but only if it parses:
            # never overwrite a good backup with a bad file.
            if self._path.exists():
                try:
                    self._parse(self._path)
                    shutil.copy2(self._path, self.backup_path)
                except (json.JSONDecodeError, ValueError, TypeError, OSError):
                    pass
            tmp_path.replace(self._path)
            self._settings = settings
            self.source = "file"
        except OSError:
            logger.exception("Failed to save settings")
            raise
