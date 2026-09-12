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
from typing import Any, Dict

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class Settings:
    # Global shortcuts (parsed by shortcuts/global_shortcut.py)
    shortcut_new_note: str = "Ctrl+Alt+N"
    shortcut_previous_note: str = "Ctrl+Alt+P"

    # Window
    window_opacity: float = 0.92
    window_width: int = 420
    window_height: int = 480
    corner_radius: int = 10

    # Appearance
    appearance_mode: str = "system"  # "system" | "light" | "dark"
    text_size: int = 13
    editor_font: str = "Segoe UI"
    background_color: str = "#1e1e1e"
    text_color: str = "#f0f0f0"
    accent_color: str = "#4c9ffe"

    def clamped(self) -> "Settings":
        """Return a copy with all values clamped/validated to safe ranges.

        Used both after loading (in case a config file was hand-edited or
        corrupted) and after the settings dialog applies changes, so an
        invalid value can never crash the app or make the window unusable
        (e.g. 0% opacity or a 0x0 window).
        """
        return dataclasses.replace(
            self,
            window_opacity=min(max(self.window_opacity, 0.35), 1.0),
            window_width=min(max(self.window_width, 260), 2000),
            window_height=min(max(self.window_height, 200), 2000),
            corner_radius=min(max(self.corner_radius, 0), 40),
            text_size=min(max(self.text_size, 8), 48),
            appearance_mode=self.appearance_mode
            if self.appearance_mode in ("system", "light", "dark")
            else "system",
        )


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
