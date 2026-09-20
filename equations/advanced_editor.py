"""Advanced equation editor support (implementation plan sections 6, 14, 15).

The actual MathLive/WebView2 widget lives in ``ui.advanced_equation_dialog``
(it needs Qt widgets and the optional ``qtwebview2`` package, and it is a
Windows-only editor). This module holds the parts that don't need a live
widget:

* the WebView2 reuse/idle lifecycle policy (section 14), and
* the advanced -> basic conversion check (section 15).

MathLive is responsible for every bit of visual equation editing; nothing
here ever renders mathematics -- the only thing that ever crosses the
boundary back into the rest of Quick Notes is a LaTeX string.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from .latex import is_representable_as_basic

# Defaults from the implementation plan; both are configurable (Settings),
# never hard-coded into behaviour.
DEFAULT_IDLE_TIMEOUT_SECONDS = 5 * 60
DEFAULT_INACTIVE_RELEASE_SECONDS = 1 * 60


class WebViewLifecycleManager(QObject):
    """Implements the WebView2 reuse policy from implementation plan
    section 14:

    * the WebView2 + MathLive instance is reused across equation edits
      while Quick Notes is open (opening it repeatedly should not reload
      MathLive every time);
    * if it goes unused for ``idle_timeout_seconds`` it may be
      unloaded/recycled to release its resources;
    * if Quick Notes' window itself is inactive/hidden for
      ``inactive_release_seconds`` (a longer period), the instance is
      fully released rather than retained.

    This class only tracks *when* those things should happen (via the
    ``should_recycle`` / ``should_release`` signals) -- actually tearing
    down or recreating the WebView2 widget is the owner's job (see
    ``ui.editor.NoteEditor``).
    """

    should_recycle = Signal()
    should_release = Signal()

    def __init__(
        self,
        idle_timeout_seconds: int = DEFAULT_IDLE_TIMEOUT_SECONDS,
        inactive_release_seconds: int = DEFAULT_INACTIVE_RELEASE_SECONDS,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.idle_timeout_seconds = max(1, int(idle_timeout_seconds))
        self.inactive_release_seconds = max(1, int(inactive_release_seconds))

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self.should_recycle.emit)

        self._inactive_timer = QTimer(self)
        self._inactive_timer.setSingleShot(True)
        self._inactive_timer.timeout.connect(self.should_release.emit)

    def configure(
        self,
        idle_timeout_seconds: Optional[int] = None,
        inactive_release_seconds: Optional[int] = None,
    ) -> None:
        """Update the configurable timeouts (e.g. after Settings change)."""
        if idle_timeout_seconds is not None:
            self.idle_timeout_seconds = max(1, int(idle_timeout_seconds))
        if inactive_release_seconds is not None:
            self.inactive_release_seconds = max(1, int(inactive_release_seconds))

    def notify_used(self) -> None:
        """Call whenever the advanced editor is opened or interacted with."""
        self._inactive_timer.stop()
        self._idle_timer.start(self.idle_timeout_seconds * 1000)

    def notify_app_hidden(self) -> None:
        """Call when Quick Notes' window is hidden (e.g. sent to the tray)."""
        self._inactive_timer.start(self.inactive_release_seconds * 1000)

    def notify_app_shown(self) -> None:
        """Call when Quick Notes' window becomes visible/focused again."""
        self._inactive_timer.stop()

    def stop(self) -> None:
        """Stop both timers (e.g. on application shutdown)."""
        self._idle_timer.stop()
        self._inactive_timer.stop()


def try_convert_to_basic(latex: str) -> Optional[str]:
    """Attempt the advanced -> basic conversion from implementation plan
    section 15.

    LaTeX is the single canonical representation, so "converting" never
    rewrites the string -- it only decides whether it is safe to reopen in
    the basic editor. Returns ``latex`` unchanged if so, or None if the
    equation should stay an advanced equation rather than risk destroying
    its structure.
    """
    if is_representable_as_basic(latex):
        return latex
    return None
