"""Numpy-only fitting of the word head. Lives in ``classify/`` (not ``dev_tools``) because the
in-app training flow (``classify/training``) fits heads on the user's machine; sklearn is not
needed for this.

``fit_mil`` is a multiple-instance fit: it trains a WORD head from BLOCK labels only (a block
has a label if at least one of its words does, noisy-or). ``mask`` says which (block, label)
pairs are actually known: reviewed training data knows a label for the snippets the user saw,
and nothing about the labels it never showed. Pairs outside the mask are left out of that
label's fit instead of being counted as negatives.
"""
from __future__ import annotations

from typing import List, Optional, Sequence

import numpy as np

from classify.span_head import LinearHead, standardiser
from classify.types import LABELS


def fit_mil(blocks: List[np.ndarray], Y: np.ndarray, labels: Sequence[str] = LABELS, l2: float = 1e-2,
            epochs: int = 250, lr: float = 0.03, seed: int = 0, init_bias: float = -3.0,
            mask: Optional[np.ndarray] = None) -> LinearHead:
    """Noisy-or multiple-instance logistic fit. ``blocks[i]`` is the (n_words, d) feature
    matrix of block i, ``Y[i, k]`` its block label, ``mask[i, k]`` (default: all known)
    whether that pair is known at all. Adam, full batch."""
    rng = np.random.default_rng(seed)
    allx = np.concatenate([b for b in blocks if len(b)], axis=0)
    mean, scale = standardiser(allx)
    Z = [((b - mean) / scale).astype(np.float32) for b in blocks]
    owner = np.concatenate([np.full(len(z), i) for i, z in enumerate(Z)])
    X = np.concatenate(Z, axis=0)
    n_total, d = len(blocks), X.shape[1]
    lens = np.array([len(z) for z in Z])
    starts = np.concatenate([[0], np.cumsum(lens)[:-1]]) if n_total else np.zeros(0, dtype=int)
    known = np.ones((n_total, len(labels)), dtype=bool) if mask is None else np.asarray(mask, dtype=bool)
    if known.shape != (n_total, len(labels)):
        raise ValueError("mask must have one row per block and one column per label")
    coef = np.zeros((len(labels), d), dtype=np.float32)
    intercept = np.full(len(labels), -12.0, dtype=np.float32)
    for k in range(len(labels)):
        sel = np.flatnonzero(known[:, k])
        y = Y[sel, k].astype(np.float32)
        if y.sum() < 2:
            continue
        if len(sel) == n_total:
            Xk, ownerk = X, owner
        else:                                   # only the blocks whose label k is known
            rows = np.concatenate([np.arange(starts[i], starts[i] + lens[i]) for i in sel]).astype(int)
            Xk = X[rows]
            ownerk = np.concatenate([np.full(lens[i], j) for j, i in enumerate(sel)])
        n_blocks = len(sel)
        w = rng.normal(0, 0.01, d).astype(np.float32)
        b = np.float32(init_bias)
        m_w, v_w, m_b, v_b = np.zeros_like(w), np.zeros_like(w), 0.0, 0.0
        pos_weight = float((1 - y).sum() / max(y.sum(), 1))
        for t in range(1, epochs + 1):
            p = 1.0 / (1.0 + np.exp(-np.clip(Xk @ w + b, -30, 30)))
            log1m = np.log(np.clip(1 - p, 1e-7, 1.0))
            sum_log = np.bincount(ownerk, weights=log1m, minlength=n_blocks)
            P = 1.0 - np.exp(sum_log)                               # block probability
            P = np.clip(P, 1e-6, 1 - 1e-6)
            dL_dP = np.where(y == 1, -pos_weight / P, 1.0 / (1 - P))
            dL_dp = dL_dP[ownerk] * (1 - P)[ownerk] / np.clip(1 - p, 1e-6, 1.0)
            g = dL_dp * p * (1 - p)
            grad_w = (Xk.T @ g) / n_blocks + l2 * w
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
