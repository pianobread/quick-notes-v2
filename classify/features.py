"""Format features for one block. The single implementation used by the app, the
training script and the benchmark harness, so training and serving cannot drift."""
from __future__ import annotations

from typing import List

from classify.types import BlockInfo

FEATURES_VERSION = 2

FEATURE_NAMES = (
    "heading", "bold_any", "checkbox", "ends_question", "ends_colon",
    "words_60", "digit_ratio", "rel_pos", "is_first", "is_last",
    "list_item", "bold_fraction",
)


def format_features(block: BlockInfo) -> List[float]:
    """Feature set v2: the ten harness features plus ``list_item`` and ``bold_fraction``."""
    text = block.text
    stripped = text.rstrip()
    words = len(text.split())
    digits = sum(ch.isdigit() for ch in text)
    n = max(block.n_in_note, 1)
    rel = block.pos / (n - 1) if n > 1 else 0.0
    return [
        min(max(block.heading, 0), 3) / 3.0,
        1.0 if block.bold_any else 0.0,
        1.0 if block.checkbox else 0.0,
        1.0 if stripped.endswith("?") else 0.0,
        1.0 if stripped.endswith(":") else 0.0,
        min(words / 60.0, 1.0),
        digits / len(text) if text else 0.0,
        min(max(rel, 0.0), 1.0),
        1.0 if block.pos == 0 else 0.0,
        1.0 if block.pos >= n - 1 else 0.0,
        1.0 if block.list_item else 0.0,
        min(max(block.bold_fraction, 0.0), 1.0),
    ]
