"""Fitting code for the span heads (dev-only: sklearn and numpy, never shipped).

* ``fit_logistic``: ordinary supervised fit, one logistic regression per label.
* ``fit_mil``: multiple-instance fit. Trains a WORD head from BLOCK labels only: a block
  has a label if at least one of its words does (noisy-or). This is the route that needs no
  span annotation; the owner's block labels are enough to start with.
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


def fit_mil(blocks: List[np.ndarray], Y: np.ndarray, labels: Sequence[str] = LABELS, l2: float = 1e-2,
            epochs: int = 250, lr: float = 0.03, seed: int = 0, init_bias: float = -3.0) -> LinearHead:
    """Noisy-or multiple-instance logistic fit. ``blocks[i]`` is the (n_words, d) feature
    matrix of block i, ``Y[i, k]`` its block label. Adam, full batch."""
    rng = np.random.default_rng(seed)
    allx = np.concatenate([b for b in blocks if len(b)], axis=0)
    mean, scale = standardiser(allx)
    Z = [((b - mean) / scale).astype(np.float32) for b in blocks]
    owner = np.concatenate([np.full(len(z), i) for i, z in enumerate(Z)])
    X = np.concatenate(Z, axis=0)
    n_blocks, d = len(blocks), X.shape[1]
    coef = np.zeros((len(labels), d), dtype=np.float32)
    intercept = np.full(len(labels), -12.0, dtype=np.float32)
    for k in range(len(labels)):
        y = Y[:, k].astype(np.float32)
        if y.sum() < 2:
            continue
        w = rng.normal(0, 0.01, d).astype(np.float32)
        b = np.float32(init_bias)
        m_w, v_w, m_b, v_b = np.zeros_like(w), np.zeros_like(w), 0.0, 0.0
        pos_weight = float((1 - y).sum() / max(y.sum(), 1))
        for t in range(1, epochs + 1):
            p = 1.0 / (1.0 + np.exp(-np.clip(X @ w + b, -30, 30)))
            log1m = np.log(np.clip(1 - p, 1e-7, 1.0))
            sum_log = np.bincount(owner, weights=log1m, minlength=n_blocks)
            P = 1.0 - np.exp(sum_log)                               # block probability
            P = np.clip(P, 1e-6, 1 - 1e-6)
            dL_dP = np.where(y == 1, -pos_weight / P, 1.0 / (1 - P))
            dL_dp = dL_dP[owner] * (1 - P)[owner] / np.clip(1 - p, 1e-6, 1.0)
            g = dL_dp * p * (1 - p)
            grad_w = (X.T @ g) / n_blocks + l2 * w
            grad_b = g.sum() / n_blocks
            m_w = 0.9 * m_w + 0.1 * grad_w
            v_w = 0.999 * v_w + 0.001 * grad_w ** 2
            m_b = 0.9 * m_b + 0.1 * grad_b
            v_b = 0.999 * v_b + 0.001 * grad_b ** 2
            c1, c2 = 1 - 0.9 ** t, 1 - 0.999 ** t
            w = w - lr * (m_w / c1) / (np.sqrt(v_w / c2) + 1e-8)
            b = b - lr * (m_b / c1) / (np.sqrt(v_b / c2) + 1e-8)
        coef[k], intercept[k] = w, b
    return LinearHead(tuple(labels), mean, scale, coef, intercept)
