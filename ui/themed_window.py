"""``ThemedWindowMixin``: the single window base of Quick Notes.

Mix it in *before* the Qt class (``class Foo(ThemedWindowMixin, QWidget)``) and call
``init_themed()`` once the widget is constructed. The window then

* paints the shared rounded, translucent background (``ui/backdrop.py``),
* uses the shared stylesheet, so buttons, fields, lists and tabs are translucent too,
* follows ``AppearanceManager`` live: a change in Settings reaches it at once,
  whether it was open at the time or opened later.

Windows with extras (the note editor, the equation palette) override
``on_appearance_changed``.
"""
from __future__ import annotations

from ui.appearance import Appearance, appearance_manager
from ui import popup_surface, scroll_reveal, stay_on_top
from ui.backdrop import BackdropMixin


class ThemedWindowMixin(BackdropMixin):
    def init_themed(self) -> None:
        popup_surface.install()          # menus / drop-downs / autocomplete lists: Acrylic or opaque
        scroll_reveal.install()          # horizontal scroll bars only on hover
        stay_on_top.install()            # windows opened from an always-on-top window stay on top
        self.init_backdrop()
        # Marks the windows that paint their own backdrop. Other dialogs that inherit the
        # stylesheet (QColorDialog...) keep an opaque background, see ui/theme.py.
        self.setProperty("themedWindow", True)
        self._appearance = appearance_manager().current
        appearance_manager().changed.connect(self._follow_appearance)
        self._follow_appearance(self._appearance)

    @property
    def appearance(self) -> Appearance:
        return self._appearance

    def _follow_appearance(self, appearance: Appearance) -> None:
        self._appearance = appearance
        self.setStyleSheet(appearance.stylesheet)
        self.configure_backdrop(appearance.backdrop_config())
        self.on_appearance_changed(appearance)
        self.update()

    def on_appearance_changed(self, appearance: Appearance) -> None:
        """Hook for subclasses: called after the stylesheet and backdrop were updated.
        It can run during construction, so guard widgets that may not exist yet."""

    def paintEvent(self, event) -> None:  # noqa: N802
        self.paint_backdrop()
        super().paintEvent(event)
