#!/usr/bin/env python3
"""Compare the kit's original regex rules with the app's rules (classify/rules.py) on labelled
notes. No model, no downloads. Usage: python rules_eval.py [data files...]"""
import sys
from itertools import groupby
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score, precision_score, recall_score

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))
import bench  # noqa: E402
from classify.engine import RulesEngine  # noqa: E402
from classify.markup import from_markup  # noqa: E402


def main(paths):
    blocks = bench.parse_files(paths or [HERE / "data" / "notes.txt"])
    Y = np.array([[lab in b.labels for lab in bench.LABELS] for b in blocks], dtype=int)
    mask = np.array([b.labeled for b in blocks])
    kit = bench.rules_predict(blocks)
    app = np.zeros_like(kit)
    i = 0
    for _, grp in groupby(blocks, key=lambda b: b.doc):
        group = list(grp)
        infos = from_markup([b.text for b in group])
        for res in RulesEngine().classify(infos):
            for j, lab in enumerate(bench.LABELS):
                app[i, j] = lab in res.labels
            i += 1
    for name, P in (("kit rules", kit), ("app rules (classify/rules.py)", app)):
        print(name)
        scores = []
        for j, lab in enumerate(bench.LABELS):
            y, p = Y[mask, j], P[mask, j]
            if not y.sum():
                continue
            f1 = f1_score(y, p, zero_division=0)
            scores.append(f1)
            print(f"  {lab:5} P={precision_score(y, p, zero_division=0):.2f} "
                  f"R={recall_score(y, p, zero_division=0):.2f} F1={f1:.2f} n={y.sum()}")
        print(f"  macro F1 {np.mean(scores):.3f}")


if __name__ == "__main__":
    main(sys.argv[1:])
