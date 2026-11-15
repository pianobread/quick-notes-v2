"""Paint-only highlights for blocks the note classifier labels.

The overlay only ever produces ``QTextEdit.ExtraSelection`` objects. It never touches the
document's text or formatting, its modified flag, the undo stack, autosave or history
(Qt's HTML round trip would drop stored markup anyway, and labels are derived data).

Prototype scope: the rules engine runs on the UI thread (a few milliseconds for a normal
note, measured in tests). The model engine of phase 3 will run through a worker job; the
overlay only talks to the ``Classifier`` interface.
"""
from __future__ import annotations

import logging
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QTextBlock, QTextCursor, QTextFormat
from PySide6.QtWidgets import QTextEdit

from app.palette import contrast, parse_color
from classify.engine import CachedClassifier, RulesEngine
from classify.types import LABEL_NAMES, LABELS, LabelResult
from ui.classifier_adapter import blocks_from_document

logger = logging.getLogger(__name__)

#: Base hue per label (RGB). Blended at low alpha over the note background.
LABEL_COLORS: Dict[str, Tuple[int, int, int]] = {
    "def": (66, 133, 244),     # blue
    "key": (251, 188, 5),      # amber
    "act": (52, 168, 83),      # green
    "q": (171, 71, 188),       # purple
    "ex": (0, 172, 193),       # teal
    "warn": (234, 67, 53),     # red
}

DEBOUNCE_MS = 800
MIN_TEXT_CONTRAST = 4.5


def tint_for(label: str, background: Tuple[int, int, int], text: Tuple[int, int, int],
             alpha: int = 70) -> QColor:
    """The highlight colour for ``label``: translucent, and weakened until the note text
    keeps WCAG 4.5:1 against the blended result (so it never hurts readability)."""
    base = LABEL_COLORS.get(label, (128, 128, 128))
    a = max(min(alpha, 255), 0)
    while a > 8:
        blended = tuple(round(background[i] * (1 - a / 255) + base[i] * (a / 255)) for i in range(3))
        if contrast(text, blended) >= MIN_TEXT_CONTRAST:
            break
        a -= 6
    return QColor(base[0], base[1], base[2], max(a, 0))


class ClassifierOverlay(QObject):
    """Owned by a ``NoteEditor``. Call :meth:`configure` from the settings."""

    #: Emitted with the list of ExtraSelections to show (the editor composes them).
    selections_changed = Signal(object)

    def __init__(self, editor: QTextEdit):
        super().__init__(editor)
        self._editor = editor
        self._enabled = False
        self._shown: FrozenSet[str] = frozenset(LABELS)
        self._engine_mode = "auto"
        self._classifier: Optional[CachedClassifier] = None
        self._background = (30, 30, 30)
        self._text = (240, 240, 240)
        self._by_block: Dict[int, LabelResult] = {}   # QTextBlock.position() -> result
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(DEBOUNCE_MS)
        self._timer.timeout.connect(self.refresh)
        self._connected = False

    # -- configuration ---------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._enabled

    def configure(self, enabled: bool, labels: Sequence[str], engine: str = "auto") -> None:
        shown = frozenset(label for label in labels if label in LABELS)
        changed = (enabled != self._enabled or shown != self._shown or engine != self._engine_mode)
        self._shown = shown
        self._engine_mode = engine
        if enabled != self._enabled:
            self._enabled = enabled
            self._set_connected(enabled)
        if changed:
            self._classifier = None     # engine choice may have changed: rebuild lazily
            self.refresh()

    def set_colors(self, background: str, text: str) -> None:
        bg, fg = parse_color(background), parse_color(text)
        if (bg, fg) != (self._background, self._text):
            self._background, self._text = bg, fg
            if self._enabled:
                self.refresh()

    def toggle(self) -> bool:
        self.configure(not self._enabled, sorted(self._shown), self._engine_mode)
        return self._enabled

    def _set_connected(self, on: bool) -> None:
        document = self._editor.document()
        if on and not self._connected:
            document.contentsChanged.connect(self._on_contents_changed)
            self._connected = True
        elif not on and self._connected:
            try:
                document.contentsChanged.disconnect(self._on_contents_changed)
            except (TypeError, RuntimeError):
                pass
            self._connected = False

    # -- computing --------------------------------------------------------------

    def _on_contents_changed(self) -> None:
        self._timer.start()      # restarts: fires 800 ms after the last edit

    def _engine(self) -> CachedClassifier:
        if self._classifier is None:
            # Only the rules engine exists until the model path lands (phase 3), so every
            # engine setting falls back to it.
            self._classifier = CachedClassifier(RulesEngine())
        return self._classifier

    def refresh(self) -> None:
        """Recompute and publish the selections. Never raises: a failure shows no highlights."""
        self._timer.stop()
        if not self._enabled:
            self._by_block = {}
            self.selections_changed.emit([])
            return
        try:
            pairs = blocks_from_document(self._editor.document())
            results = self._engine().classify([info for _, info in pairs])
            self._by_block = {block.position(): res for (block, _), res in zip(pairs, results)}
            self.selections_changed.emit(self._build_selections(pairs, results))
        except Exception:  # noqa: BLE001 - a highlight problem must never reach the user
            logger.exception("Highlights failed; turning them off for this session")
            self._enabled = False
            self._set_connected(False)
            self._by_block = {}
            self.selections_changed.emit([])

    def _primary(self, result: LabelResult) -> Optional[str]:
        for label in LABELS:        # fixed priority order when several labels apply
            if label in result.labels and label in self._shown:
                return label
        return None

    def _build_selections(self, pairs, results) -> List["QTextEdit.ExtraSelection"]:
        selections: List[QTextEdit.ExtraSelection] = []
        for (block, _), result in zip(pairs, results):
            label = self._primary(result)
            if label is None:
                continue
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(tint_for(label, self._background, self._text))
            sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.cursor = QTextCursor(block)
            selections.append(sel)
        return selections

    # -- tooltip ----------------------------------------------------------------

    def tooltip_for_block(self, block: QTextBlock) -> str:
        result = self._by_block.get(block.position())
        if result is None:
            return ""
        names = [LABEL_NAMES[l] for l in LABELS if l in result.labels and l in self._shown]
        return ", ".join(names)
