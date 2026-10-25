"""The one place the app's look lives.

``Appearance`` is a snapshot of everything that decides how a Quick Notes window looks:
the resolved colour palette, the window opacity, the backdrop style (solid / Acrylic /
Mica) and the corner radius. ``AppearanceManager`` holds the current one and tells every
window when it changes.

Windows do not pass themes to each other. The note window publishes the appearance when
the settings are applied (``appearance_manager().set(...)``) and every themed window
(``ui/themed_window.py``) follows it on its own, including windows opened later.
A new window therefore needs no wiring: derive from ``ThemedDialog`` and it looks right.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Dict, Optional

import logging

from PySide6.QtCore import QObject, Signal

from ui.backdrop import BackdropConfig, is_dark
from ui.theme import build_stylesheet, detect_dark_system, stylesheet_parses

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Appearance:
    theme: Dict[str, str] = field(default_factory=dict)
    window_opacity: float = 0.92
    background_style: str = "solid"      # solid | acrylic | mica
    backdrop_tint: float = 0.55          # legacy, unused: Acrylic follows the opacity
    corner_radius: int = 10

    @classmethod
    def from_settings(cls, settings, is_dark_system: Optional[bool] = None) -> "Appearance":
        from app.settings import resolve_theme       # late: app.settings is not a UI module
        dark = detect_dark_system() if is_dark_system is None else is_dark_system
        style = str(settings.background_style)
        # Each style has its own level, so switching between them never makes one nearly
        # opaque or the other nearly invisible. ``window_opacity`` here is the one in use.
        opacity = settings.acrylic_opacity if style == "acrylic" else settings.window_opacity
        return cls(
            theme=dict(resolve_theme(settings, dark)),
            window_opacity=float(opacity),
            background_style=style,
            backdrop_tint=float(settings.backdrop_tint),
            corner_radius=int(settings.corner_radius),
        )

    @cached_property
    def stylesheet(self) -> str:
        """The QSS every themed window uses (translucent controls, see ``ui/theme.py``)."""
        css = build_stylesheet(self.theme, transparent_surfaces=True)
        if not stylesheet_parses(css):
            # One bad rule makes Qt drop the WHOLE sheet (every window loses its look), so a
            # sheet that does not parse is rebuilt without the image-based marks.
            logger.warning("The stylesheet did not parse; rebuilding it without indicator images")
            css = build_stylesheet(self.theme, transparent_surfaces=True, images=False)
        return css

    @property
    def background(self) -> str:
        return str(self.theme.get("background_color", "#1e1e1e"))

    def backdrop_config(self) -> BackdropConfig:
        bg = self.background
        return BackdropConfig(
            style=self.background_style,
            background=bg,
            border=str(self.theme.get("border_color", "#3e3e3e")),
            opacity=self.window_opacity,
            tint=self.backdrop_tint,
            radius=self.corner_radius,
            dark=is_dark(bg),
        )


class AppearanceManager(QObject):
    """Holds the current ``Appearance`` and emits ``changed`` when it is replaced."""

    changed = Signal(object)

    def __init__(self, initial: Optional[Appearance] = None):
        super().__init__()
        self._current = initial if initial is not None else _default_appearance()

    @property
    def current(self) -> Appearance:
        return self._current

    def set(self, appearance: Appearance) -> bool:
        """Make ``appearance`` current. Returns False (and emits nothing) if it is the
        same as the current one."""
        if appearance == self._current:
            return False
        self._current = appearance
        self.changed.emit(appearance)
        return True


def _default_appearance() -> Appearance:
    from app.settings import Settings
    return Appearance.from_settings(Settings(), is_dark_system=True)


_manager: Optional[AppearanceManager] = None


def appearance_manager() -> AppearanceManager:
    """The application-wide manager (created on first use)."""
    global _manager
    if _manager is None:
        _manager = AppearanceManager()
    return _manager


def reset_appearance_manager() -> None:
    """Forget the shared manager (tests)."""
    global _manager
    _manager = None
