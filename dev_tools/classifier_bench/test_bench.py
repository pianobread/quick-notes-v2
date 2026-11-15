"""Tests for the context logic in bench.py. Run: python -m pytest -q test_bench.py
(or: python test_bench.py). BENCH_MODULE=<name> lets mutation checks swap the module."""
import importlib
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
B = importlib.import_module(os.environ.get("BENCH_MODULE", "bench"))


def blk(doc, pos, n, text="x", labels=()):
    return B.Block(doc, pos, n, text, set(labels), True)


def unit(*v):
    v = np.array(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def one_doc(n):
    return [blk(0, i, n) for i in range(n)]


def test_dataset_parses_and_labels_are_valid():
    blocks = B.parse_files([B.HERE / "data" / "notes.txt"])
    assert len({b.doc for b in blocks}) == 31
    assert all(b.labels <= set(B.LABELS) for b in blocks)
    d0 = [b for b in blocks if b.doc == 0]
    assert [b.pos for b in d0] == list(range(len(d0)))
    assert all(b.n_in_doc == len(d0) for b in d0)


def test_unreviewed_lines_are_ignored(tmp_path=None):
    import tempfile
    d = Path(tempfile.mkdtemp())
    f = d / "x.txt"
    f.write_text("=== a\n?:def,key | A thing is a thing.\n? | Plain.\nq | Why?\n- | Nothing.\n", encoding="utf-8")
    bl = B.parse_files([f])
    assert [b.labeled for b in bl] == [False, False, True, True]
    assert bl[2].labels == {"q"} and bl[3].labels == set()


def test_adjacent_is_mean_of_two_neighbours():
    E = np.stack([unit(1, 0, 0), unit(0, 1, 0), unit(0, 0, 1), unit(1, 1, 0)])
    C = B.context_matrix(E, one_doc(4), "adjacent")
    want = (E[0] + E[2]) / np.linalg.norm(E[0] + E[2])
    assert np.allclose(C[1], want, atol=1e-5)


def test_context_never_crosses_documents():
    # block 0 (doc 0) is identical to block 1 (doc 1); it must still not see it
    E = np.stack([unit(1, 0, 0), unit(1, 0, 0), unit(0, 1, 0)])
    blocks = [blk(0, 0, 1), blk(1, 0, 2), blk(1, 1, 2)]
    for strat in ("adjacent", "window", "related", "random"):
        C = B.context_matrix(E, blocks, strat, k=2)
        assert np.allclose(C[0], 0), strat            # single-block doc: no context
        assert np.allclose(C[1], E[2], atol=1e-5), strat  # only its own doc's block


def test_related_picks_the_most_similar_not_the_nearest():
    # target is block 0; block 1 is adjacent but unrelated, block 3 is far but identical
    E = np.stack([unit(1, 0, 0), unit(0, 1, 0), unit(0, 0, 1), unit(1, 0, 0)])
    C = B.context_matrix(E, one_doc(4), "related", W=4, k=1)
    assert np.allclose(C[0], E[3], atol=1e-5)


def test_related_ties_go_to_the_nearer_block():
    # blocks 1 and 3 are equally (within delta) similar to block 0; nearer one (1) wins
    a = unit(1, 0, 0, 0)
    # block 3 is slightly MORE similar (0.995 vs 0.98) but both fall in the same 0.05 bucket
    E = np.stack([a, unit(1, 0.2, 0, 0), unit(0, 0, 1, 0), unit(1, 0.1, 0, 0)])
    C = B.context_matrix(E, one_doc(4), "related", W=4, k=1, delta=0.05)
    assert np.allclose(C[0], E[1], atol=1e-5)


def test_related_is_deterministic_random_is_seeded():
    rng = np.random.default_rng(0)
    E = B._norm(rng.normal(size=(12, 16)).astype(np.float32))
    bl = one_doc(12)
    assert np.array_equal(B.context_matrix(E, bl, "related", seed=0), B.context_matrix(E, bl, "related", seed=9))
    r0a, r0b = B.context_matrix(E, bl, "random", seed=0), B.context_matrix(E, bl, "random", seed=0)
    r1 = B.context_matrix(E, bl, "random", seed=1)
    assert np.array_equal(r0a, r0b)
    assert not np.allclose(r0a, r1)


def test_window_is_limited_to_W_blocks():
    E = B._norm(np.eye(6, dtype=np.float32))
    C = B.context_matrix(E, one_doc(6), "window", W=1)
    assert np.allclose(C[0], E[1], atol=1e-5)  # sees only block 1


def test_folds_keep_a_note_in_one_fold():
    blocks = B.parse_files([B.HERE / "data" / "notes.txt"])
    fold = B.folds_for(blocks, 5, 0)
    seen = {}
    for b, f in zip(blocks, fold):
        assert seen.setdefault(b.doc, f) == f
    assert len(set(fold)) == 5


def test_rules_fire_on_question_marks():
    blocks = [blk(0, 0, 2, "Why is the sky blue?"), blk(0, 1, 2, "The sky is blue.")]
    P = B.rules_predict(blocks)
    j = B.LABELS.index("q")
    assert P[0, j] == 1 and P[1, j] == 0


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
