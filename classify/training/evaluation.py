"""Score two models on the same held-out reviewed examples and decide whether the new one
is better. Only pairs the user judged count; nothing is guessed about the rest.

Both models are run as the app would run them (``engine.classify``), so the comparison is of
what the user would see, not of a head in isolation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from classify.training.dataset import Example
from classify.training.teachers import classify_all
from classify.types import LABEL_NAMES, LABELS


@dataclass
class LabelMetrics:
    positives: int = 0
    negatives: int = 0
    ap: Optional[float] = None           # average precision: how well the scores rank right above wrong
    precision: Optional[float] = None    # of what the model shows, how much is right
    recall: Optional[float] = None
    f1: Optional[float] = None


@dataclass
class Metrics:
    per_label: Dict[str, LabelMetrics]
    items: int = 0


def average_precision(scores: np.ndarray, y: np.ndarray) -> Optional[float]:
    """Area under the precision-recall curve (ties count together). ``None`` without positives."""
    scores, y = np.asarray(scores, dtype=float), np.asarray(y, dtype=float)
    total = y.sum()
    if total == 0:
        return None
    order = np.argsort(-scores, kind="stable")
    s, t = scores[order], y[order]
    tp = np.cumsum(t)
    shown = np.arange(1, len(s) + 1)
    last = np.r_[s[1:] != s[:-1], True]
    precision, recall = tp[last] / shown[last], tp[last] / total
    previous = np.r_[0.0, recall[:-1]]
    return float(((recall - previous) * precision).sum())


def score_examples(engine, examples: Sequence[Example]) -> Tuple[np.ndarray, np.ndarray]:
    """(scores, shown), both (n, n_labels): the engine's score per label and whether it highlights it."""
    results = classify_all(engine, [e.block for e in examples])
    scores = np.zeros((len(examples), len(LABELS)), dtype=np.float32)
    shown = np.zeros((len(examples), len(LABELS)), dtype=bool)
    for i, result in enumerate(results):
        for k, label in enumerate(LABELS):
            scores[i, k] = result.scores.get(label, 0.0)
            shown[i, k] = label in result.labels
    return scores, shown


def measure(engine, examples: Sequence[Example]) -> Metrics:
    scores, shown = score_examples(engine, examples)
    per_label: Dict[str, LabelMetrics] = {}
    for k, label in enumerate(LABELS):
        rows = [i for i, e in enumerate(examples) if label in e.reviewed]
        y = np.array([1.0 if label in examples[i].positive else 0.0 for i in rows])
        m = LabelMetrics(positives=int(y.sum()), negatives=int(len(rows) - y.sum()))
        if rows:
            m.ap = average_precision(scores[rows, k], y)
            pred = shown[rows, k]
            tp = float((pred * y).sum())
            m.precision = tp / pred.sum() if pred.sum() else None
            m.recall = tp / y.sum() if y.sum() else None
            if m.precision is not None and m.recall is not None and (m.precision + m.recall) > 0:
                m.f1 = 2 * m.precision * m.recall / (m.precision + m.recall)
        per_label[label] = m
    return Metrics(per_label, len(examples))


@dataclass
class Verdict:
    install: bool
    reasons: List[str]
    compared: List[str] = field(default_factory=list)       # labels with enough examples to compare
    macro_new: Optional[float] = None
    macro_old: Optional[float] = None


MIN_POSITIVES = 5
MIN_NEGATIVES = 5
MARGIN = 0.02               # the new model must be this much better on average
MAX_DROP = 0.05             # and no compared label may be this much worse


def decide(new: Metrics, old: Metrics, min_positives: int = MIN_POSITIVES, min_negatives: int = MIN_NEGATIVES,
           margin: float = MARGIN, max_drop: float = MAX_DROP) -> Verdict:
    compared = [l for l in LABELS
                if new.per_label[l].positives >= min_positives and new.per_label[l].negatives >= min_negatives
                and new.per_label[l].ap is not None and old.per_label[l].ap is not None]
    if not compared:
        have = ", ".join(f"{LABEL_NAMES[l]} {new.per_label[l].positives}/{new.per_label[l].negatives}"
                         for l in LABELS if new.per_label[l].positives or new.per_label[l].negatives)
        return Verdict(False, [
            f"Not enough reviewed examples in the held-out notes to compare (a label needs {min_positives} "
            f"accepted and {min_negatives} turned down). Held out so far, accepted/turned down: "
            f"{have or 'nothing'}. Review more snippets, then train again."])
    macro_new = float(np.mean([new.per_label[l].ap for l in compared]))
    macro_old = float(np.mean([old.per_label[l].ap for l in compared]))
    drops = [l for l in compared if new.per_label[l].ap - old.per_label[l].ap < -max_drop]
    reasons = [f"Average precision over {', '.join(LABEL_NAMES[l] for l in compared)}: "
               f"{macro_old:.2f} now, {macro_new:.2f} new."]
    ok = True
    if macro_new - macro_old < margin:
        ok = False
        reasons.append(f"That is not better by at least {margin:.2f}.")
    for label in drops:
        ok = False
        reasons.append(f"{LABEL_NAMES[label]} got worse: {old.per_label[label].ap:.2f} to {new.per_label[label].ap:.2f}.")
    if ok:
        reasons.append("Better on average and no label got clearly worse.")
    return Verdict(ok, reasons, compared, macro_new, macro_old)
