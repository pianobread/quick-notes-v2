"""Heads that turn encoder states into labels: one per clause (``seg``) and one per word
(``word``). Features are built here, once, for training and serving. Inference is numpy only;
fitting lives in ``dev_tools/classifier/span_train.py`` (sklearn / numpy, never shipped)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

import numpy as np

from classify.segment import Segment
from classify.token_encoder import Encoded
from classify.types import LABELS, BlockInfo

SPAN_FEATURES_VERSION = 1
_KINDS = ("sentence", "continue", "contrast", "cue", "aside")


def _bold_fraction(block: BlockInfo, start: int, end: int) -> float:
    if end <= start:
        return 0.0
    covered = sum(max(0, min(b, end) - max(a, start)) for a, b in block.bold_ranges)
    return covered / (end - start)


def _segment_index(segments: Sequence[Segment], start: int) -> int:
    for i, seg in enumerate(segments):
        if start < seg.end:
            return i
    return max(len(segments) - 1, 0)


def word_features(block: BlockInfo, enc: Encoded, segments: Sequence[Segment],
                  use_context: bool = True) -> np.ndarray:
    """(n_words, dim [+ dim] + 12). Word state, optionally the block's pooled vector (a
    block-level prior for every word), and a few formatting / clause facts."""
    n = len(enc.words)
    dim = enc.word_states.shape[1] if n else enc.pooled.shape[0]
    cols = []
    for w, (a, b) in enumerate(enc.words):
        si = _segment_index(segments, a)
        seg = segments[si] if segments else Segment(0, len(block.text))
        kind = np.zeros(len(_KINDS), dtype=np.float32)
        kind[_KINDS.index(seg.kind)] = 1.0
        first_in_seg = 1.0 if (a <= seg.start + 1) else 0.0
        in_question = 1.0 if block.text[seg.start:seg.end].rstrip().endswith("?") else 0.0
        extra = np.array([
            _bold_fraction(block, a, b), block.heading / 3.0, 1.0 if block.list_item else 0.0,
            1.0 if block.checkbox else 0.0, w / max(n - 1, 1), first_in_seg, in_question,
        ], dtype=np.float32)
        cols.append(np.concatenate([extra, kind]))
    extras = np.stack(cols) if cols else np.zeros((0, 7 + len(_KINDS)), dtype=np.float32)
    parts = [enc.word_states]
    if use_context:
        parts.append(np.repeat(enc.pooled[None, :], n, axis=0))
    parts.append(extras)
    return np.concatenate(parts, axis=1) if n else np.zeros((0, dim * (2 if use_context else 1) + extras.shape[1]), dtype=np.float32)


def segment_features(block: BlockInfo, enc: Encoded, segments: Sequence[Segment],
                     use_context: bool = True) -> np.ndarray:
    """(n_segments, ...): mean word state over the clause, optionally the block vector, and
    clause-level format facts."""
    rows = []
    for i, seg in enumerate(segments):
        idx = [w for w, (a, b) in enumerate(enc.words) if a >= seg.start - 0 and b <= seg.end + 1 and enc.word_valid[w]]
        if idx:
            state = enc.word_states[idx].mean(axis=0)
        else:
            state = np.zeros(enc.pooled.shape[0], dtype=np.float32)
        kind = np.zeros(len(_KINDS), dtype=np.float32)
        kind[_KINDS.index(seg.kind)] = 1.0
        text = block.text[seg.start:seg.end]
        extra = np.array([
            _bold_fraction(block, seg.start, seg.end), block.heading / 3.0 if i == 0 else 0.0,
            1.0 if (block.list_item and i == 0) else 0.0, 1.0 if (block.checkbox and i == 0) else 0.0,
            1.0 if text.rstrip().endswith("?") else 0.0, 1.0 if i == 0 else 0.0,
            1.0 if i == len(segments) - 1 else 0.0, min(len(text.split()) / 30.0, 1.0),
        ], dtype=np.float32)
        parts = [state]
        if use_context:
            parts.append(enc.pooled)
        parts += [extra, kind]
        rows.append(np.concatenate(parts))
    if not rows:
        width = enc.pooled.shape[0] * (2 if use_context else 1) + 8 + len(_KINDS)
        return np.zeros((0, width), dtype=np.float32)
    return np.stack(rows).astype(np.float32)


@dataclass
class LinearHead:
    """Independent logistic regression per label on standardised features."""

    labels: tuple
    mean: np.ndarray
    scale: np.ndarray
    coef: np.ndarray            # (n_labels, d)
    intercept: np.ndarray       # (n_labels,)

    def proba(self, X: np.ndarray) -> np.ndarray:
        if len(X) == 0:
            return np.zeros((0, len(self.labels)), dtype=np.float32)
        z = ((X - self.mean) / self.scale) @ self.coef.T + self.intercept
        return (1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))).astype(np.float32)

    def save(self, path: str) -> None:
        np.savez(path, labels=np.array(self.labels), mean=self.mean, scale=self.scale,
                 coef=self.coef, intercept=self.intercept)

    @classmethod
    def load(cls, path: str) -> "LinearHead":
        data = np.load(path, allow_pickle=False)         # never pickle: the folder may arrive from elsewhere
        return cls(tuple(str(x) for x in data["labels"]), data["mean"], data["scale"],
                   data["coef"], data["intercept"])


def standardiser(X: np.ndarray):
    mean = X.mean(axis=0)
    scale = X.std(axis=0)
    scale[scale < 1e-6] = 1.0
    return mean.astype(np.float32), scale.astype(np.float32)


def labels_column(head: LinearHead, label: str) -> int:
    return head.labels.index(label)


__all__: List[str] = ["LinearHead", "word_features", "segment_features", "standardiser", "LABELS"]
