"""Note classifier: labels each block of a note (definition, key point, action, ...).

Qt-free, sqlite-free and independent of the rest of the app (same discipline as
``storage/``). A thin Qt adapter in ``ui/`` builds :class:`BlockInfo` from a
``QTextBlock``. See docs/plans/note-classifier-prototype.md.
"""
from classify.types import LABELS, BlockInfo, LabelResult

__all__ = ["LABELS", "BlockInfo", "LabelResult"]
