"""Fit a candidate word head from the user's reviewed examples.

Only what the user judged is learned from: a block's label counts for the fit only if the
user saw it (``Example.reviewed``). Thresholds come from out-of-fold predictions on the
training notes, so they are not tuned on the notes used to compare models later.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from classify.segment import segment
from classify.span_fit import fit_mil
from classify.span_head import LinearHead, word_features
from classify.training.dataset import Example
from classify.types import LABELS


class FitError(RuntimeError):
    pass


@dataclass
class FitConfig:
    use_context: bool = True
    precision_target: float = 0.6        # a label is shown only if its out-of-fold precision can reach this
    min_positives: int = 5               # fewer accepted examples: the label stays with the rules
    min_threshold: float = 0.25
    default_threshold: float = 0.3
    unchecked_threshold: float = 0.5     # no turned-down examples to measure precision on
    folds: int = 4
    epochs: int = 250


@dataclass
class Candidate:
    head: LinearHead
    thresholds: Dict[str, float]
    modes: Dict[str, str]
    use_context: bool
    status: Dict[str, str]               # per label: why it is on the model or on the rules
    positives: Dict[str, int]
    negatives: Dict[str, int]
    examples: int
    notes: int
    counts: Dict[str, int] = field(default_factory=dict)


def encode_examples(encoder, examples: Sequence[Example], use_context: bool):
    """(feature matrix per block, Y, mask). ``mask[i, k]``: the user judged label k in block i."""
    texts = [e.block.text for e in examples]
    encoded = []
    for k in range(0, len(texts), 16):
        encoded.extend(encoder.encode(texts[k:k + 16]))
    X = [word_features(e.block, enc, segment(e.block.text), use_context) for e, enc in zip(examples, encoded)]
    Y = np.zeros((len(examples), len(LABELS)), dtype=np.float32)
    M = np.zeros((len(examples), len(LABELS)), dtype=bool)
    for i, e in enumerate(examples):
        for k, label in enumerate(LABELS):
            if label in e.reviewed:
                M[i, k] = True
                Y[i, k] = 1.0 if label in e.positive else 0.0
    return X, Y, M


def block_scores(head: LinearHead, X: Sequence[np.ndarray]) -> np.ndarray:
    """(n_blocks, n_labels): the strongest word probability per label."""
    out = np.zeros((len(X), len(head.labels)), dtype=np.float32)
    for i, x in enumerate(X):
        if len(x):
            out[i] = head.proba(x).max(axis=0)
    return out


def _fold_of(notes: Sequence[str], folds: int) -> Dict[str, int]:
    return {uid: i % folds for i, uid in enumerate(sorted(set(notes)))}


def out_of_fold_scores(X, Y, M, notes: Sequence[str], config: FitConfig) -> Optional[np.ndarray]:
    n_notes = len(set(notes))
    folds = min(config.folds, n_notes)
    if folds < 2:
        return None
    assign = _fold_of(notes, folds)
    fold = np.array([assign[u] for u in notes])
    scores = np.zeros(Y.shape, dtype=np.float32)
    for f in range(folds):
        train = np.flatnonzero(fold != f)
        test = np.flatnonzero(fold == f)
        if not len(train) or not len(test):
            continue
        head = fit_mil([X[i] for i in train], Y[train], mask=M[train], epochs=config.epochs)
        scores[test] = block_scores(head, [X[i] for i in test])
    return scores


def pick_threshold(scores: np.ndarray, y: np.ndarray, config: FitConfig) -> Optional[float]:
    """The lowest threshold at which at least ``precision_target`` of what is shown is right
    (and at least two things are shown). ``None`` if no threshold gets there."""
    order = np.argsort(-scores, kind="stable")
    s, t = scores[order], y[order]
    tp = np.cumsum(t)
    shown = np.arange(1, len(s) + 1)
    last = np.r_[s[1:] != s[:-1], True]            # the end of each group of equal scores
    ok = last & (tp / shown >= config.precision_target) & (shown >= 2)
    if not ok.any():
        return None
    best = int(np.flatnonzero(ok).max())            # shown the most while still precise enough
    return float(max(s[best], config.min_threshold))


def fit_candidate(encoder, examples: Sequence[Example], config: Optional[FitConfig] = None,
                  progress: Callable[[str], None] = lambda message: None,
                  cancelled: Callable[[], bool] = lambda: False) -> Candidate:
    config = config or FitConfig()
    if not examples:
        raise FitError("there are no reviewed examples to learn from")
    progress("Reading the examples")
    X, Y, M = encode_examples(encoder, examples, config.use_context)
    if not any(len(x) for x in X):
        raise FitError("none of the reviewed examples has any text to learn from")
    notes = [e.note_uid for e in examples]
    positives = {l: int((Y[:, k] * M[:, k]).sum()) for k, l in enumerate(LABELS)}
    negatives = {l: int(((1 - Y[:, k]) * M[:, k]).sum()) for k, l in enumerate(LABELS)}

    progress("Choosing thresholds on the training notes")
    oof = out_of_fold_scores(X, Y, M, notes, config)
    if cancelled():
        raise FitError("cancelled")
    thresholds: Dict[str, float] = {}
    modes: Dict[str, str] = {}
    status: Dict[str, str] = {}
    for k, label in enumerate(LABELS):
        thresholds[label] = config.default_threshold
        modes[label] = "rules"
        if positives[label] < config.min_positives:
            status[label] = f"only {positives[label]} accepted; needs {config.min_positives}"
        elif negatives[label] == 0:
            thresholds[label], modes[label] = config.unchecked_threshold, "both"
            status[label] = "model on; no turned-down examples to check precision against"
        elif oof is None:
            thresholds[label], modes[label] = config.unchecked_threshold, "both"
            status[label] = "model on; too few notes to check precision"
        else:
            rows = np.flatnonzero(M[:, k])
            chosen = pick_threshold(oof[rows, k], Y[rows, k], config)
            if chosen is None:
                status[label] = f"model could not reach {config.precision_target:.0%} precision; rules only"
            else:
                thresholds[label], modes[label] = chosen, "both"
                status[label] = "model on"

    progress("Fitting the final model")
    head = fit_mil(X, Y, mask=M, epochs=config.epochs)
    return Candidate(head, thresholds, modes, config.use_context, status, positives, negatives,
                     len(examples), len(set(notes)))
