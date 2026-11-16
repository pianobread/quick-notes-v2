"""Fitting code for the span heads (dev-only: sklearn and numpy, never shipped).

* ``fit_logistic``: ordinary supervised fit, one logistic regression per label.
* ``fit_mil``: multiple-instance fit, now in ``classify/span_fit.py`` (the app trains with it
  too) and re-exported here. A block has a label if at least one of its words does (noisy-or).
"""
from __future__ import annotations

import os
import sys
from typing import List, Sequence

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from classify.span_head import LinearHead, standardiser  # noqa: E402
from classify.types import LABELS  # noqa: E402


def fit_logistic(X: np.ndarray, Y: np.ndarray, labels: Sequence[str] = LABELS, C: float = 0.5,
                 balanced: bool = True) -> LinearHead:
    """``Y`` is (n, len(labels)) 0/1. Labels with fewer than 2 positives get a head that never fires."""
    from sklearn.linear_model import LogisticRegression

    mean, scale = standardiser(X)
    Z = (X - mean) / scale
    coef = np.zeros((len(labels), X.shape[1]), dtype=np.float32)
    intercept = np.full(len(labels), -12.0, dtype=np.float32)
    for k in range(len(labels)):
        y = Y[:, k]
        if y.sum() < 2 or y.sum() == len(y):
            continue
        model = LogisticRegression(C=C, max_iter=400, class_weight="balanced" if balanced else None)
        model.fit(Z, y)
        coef[k] = model.coef_[0]
        intercept[k] = model.intercept_[0]
    return LinearHead(tuple(labels), mean, scale, coef, intercept)


from classify.span_fit import fit_mil  # noqa: E402,F401  (moved; re-exported for the dev scripts)
