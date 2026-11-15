#!/usr/bin/env python3
"""Benchmark for the note-line classifier prototype.

Compares encoders (frozen) + a small logistic head, with different ways of adding
context from neighbouring blocks, using grouped cross-validation (a whole note is
always in one fold, so no leakage between a note's lines).

Quick start:
    pip install -r requirements.txt
    python bench.py --encoders tfidf                      # offline smoke test
    python bench.py --encoders potion-8m potion-32m minilm-l6 bge-small
    python bench.py --encoders minilm-l6 --data data/notes.txt data/mine.txt

Models are downloaded from Hugging Face on first use (needs internet).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score
from sklearn.preprocessing import StandardScaler

LABELS = ["def", "key", "act", "q", "ex", "warn"]
HERE = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- data


@dataclass
class Block:
    doc: int
    pos: int          # index inside its document
    n_in_doc: int
    text: str         # raw text as written (markup kept)
    labels: set       # subset of LABELS
    labeled: bool     # False when the label field is '?'


def parse_files(paths):
    blocks, doc = [], -1
    for p in paths:
        for raw in Path(p).read_text(encoding="utf-8").splitlines():
            line = raw.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("//"):
                continue
            if line.startswith("==="):
                doc += 1
                continue
            if " | " not in line:
                raise SystemExit(f"{p}: bad line (need 'labels | text'): {line!r}")
            lab, text = line.split(" | ", 1)
            lab = lab.strip()
            if doc < 0:
                doc = 0
            labeled = not lab.startswith("?")   # "?" or "?:def,key" = not reviewed yet, ignored
            labels = set()
            if labeled and lab != "-":
                for x in lab.split(","):
                    x = x.strip()
                    if x not in LABELS:
                        raise SystemExit(f"{p}: unknown label {x!r} in {line!r}")
                    labels.add(x)
            blocks.append(Block(doc, 0, 0, text.strip(), labels, labeled))
    # positions
    by_doc = {}
    for b in blocks:
        by_doc.setdefault(b.doc, []).append(b)
    for items in by_doc.values():
        for i, b in enumerate(items):
            b.pos, b.n_in_doc = i, len(items)
    return blocks


def plain(text: str) -> str:
    """What the encoder sees: markup stripped, like plain_text in the app."""
    t = re.sub(r"^\s*#+\s*", "", text)
    t = re.sub(r"^\s*-\s*\[[ xX]\]\s*", "", t)
    t = t.replace("**", "")
    return t.strip()


def format_features(b: Block) -> np.ndarray:
    t = b.text
    p = plain(t)
    words = p.split()
    digits = sum(ch.isdigit() for ch in p) / max(len(p), 1)
    return np.array([
        float(t.lstrip().startswith("#")),
        float("**" in t),
        float(bool(re.match(r"^\s*-\s*\[[ xX]\]", t))),
        float(p.endswith("?")),
        float(p.endswith(":")),
        min(len(words), 60) / 60.0,
        digits,
        b.pos / max(b.n_in_doc - 1, 1),
        float(b.pos == 0),
        float(b.pos == b.n_in_doc - 1),
    ], dtype=np.float32)


def shared_feature_matrix(blocks, version: str = "v2"):
    """Features from ``classify.features`` (the module the app serves with), so training and
    serving cannot drift. Blocks are grouped by document and built through the markup builder."""
    sys.path.insert(0, str(HERE.parents[1]))
    from itertools import groupby
    from classify.features import format_features as shared
    from classify.markup import from_markup
    rows = []
    for _, grp in groupby(blocks, key=lambda b: b.doc):
        group = list(grp)
        infos = from_markup([b.text for b in group])
        if len(infos) != len(group):
            raise SystemExit("a line produced no classifiable text; fix it or mark it '-'")
        for info in infos:
            rows.append(shared(info))
    return np.array(rows, dtype=np.float32)


# --------------------------------------------------------------------------- rules baseline

RULES = {
    "def": re.compile(r"(\bis defined as\b|\brefers? to\b|\bmeans\b|^[^.?!]{2,60}?\b(is|are)\s+(a|an|the)\b)", re.I),
    "key": re.compile(r"(\*\*|\bimportant\b|\bdecision\b|\bkey\b|\bmain\b|\bcentral\b|\bmatters?\b|\bbiggest\b|\bsingle priority\b|\bcore\b)", re.I),
    "act": re.compile(r"(^\s*-\s*\[ \]|^(buy|call|email|send|submit|review|prepare|finish|book|check|write|ask|practice|read|set|renew|cancel|order|draft|find|try|do|add|run|re-read|rewrite|talk|charge|sketch|remember|reply|set)\b|\b\w+ to \w+ .*\b(by|before)\b|\bbefore the\b)", re.I),
    "q": re.compile(r"\?\s*$"),
    "ex": re.compile(r"(\bfor example\b|\be\.g\.|\bfor instance\b|\bexample\b|\bsuch as\b)", re.I),
    "warn": re.compile(r"(\bdon'?t\b|\bdo not\b|\bnever\b|\bcareful\b|\bbeware\b|\bavoid\b|\bwatch out\b|\bwarning\b|\bnot interchangeable\b)", re.I),
}


def rules_predict(blocks):
    P = np.zeros((len(blocks), len(LABELS)), dtype=int)
    for i, b in enumerate(blocks):
        for j, lab in enumerate(LABELS):
            if RULES[lab].search(plain(b.text) if lab not in ("key", "act") else b.text.strip()):
                P[i, j] = 1
    return P


# --------------------------------------------------------------------------- encoders


class TfidfSvd:
    """Offline stand-in so the harness can be tested without downloads.
    Fitted on all block texts (unsupervised, no labels)."""
    name = "tfidf-svd"

    def __init__(self, dim=64):
        self.dim = dim

    def load(self, texts):
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)
        X = self.vec.fit_transform(texts)
        d = max(2, min(self.dim, X.shape[1] - 1, X.shape[0] - 1))
        self.svd = TruncatedSVD(d, random_state=0).fit(X)

    def encode(self, texts):
        Z = self.svd.transform(self.vec.transform(texts))
        return _norm(Z)

    def info(self):
        return {"params_m": None}


class Static:
    def __init__(self, name, hf_id):
        self.name, self.hf_id = name, hf_id

    def load(self, texts):
        from model2vec import StaticModel
        self.m = StaticModel.from_pretrained(self.hf_id)

    def encode(self, texts):
        return _norm(np.asarray(self.m.encode(texts), dtype=np.float32))

    def info(self):
        try:
            return {"params_m": round(self.m.embedding.size / 1e6, 1)}
        except Exception:
            return {"params_m": None}


class ST:
    def __init__(self, name, hf_id, prompt_name=None):
        self.name, self.hf_id, self.prompt_name = name, hf_id, prompt_name

    def load(self, texts):
        from sentence_transformers import SentenceTransformer
        self.m = SentenceTransformer(self.hf_id, device="cpu")

    def encode(self, texts):
        kw = {}
        if self.prompt_name and self.prompt_name in getattr(self.m, "prompts", {}):
            kw["prompt_name"] = self.prompt_name
        Z = self.m.encode(texts, batch_size=32, show_progress_bar=False,
                          convert_to_numpy=True, **kw)
        return _norm(np.asarray(Z, dtype=np.float32))

    def info(self):
        try:
            n = sum(p.numel() for p in self.m.parameters())
            return {"params_m": round(n / 1e6, 1)}
        except Exception:
            return {"params_m": None}


def _norm(Z):
    n = np.linalg.norm(Z, axis=1, keepdims=True)
    return (Z / np.maximum(n, 1e-9)).astype(np.float32)


ENCODERS = {
    "tfidf": lambda: TfidfSvd(),
    "potion-8m": lambda: Static("potion-base-8M", "minishlab/potion-base-8M"),
    "potion-32m": lambda: Static("potion-base-32M", "minishlab/potion-base-32M"),
    "minilm-l6": lambda: ST("all-MiniLM-L6-v2", "sentence-transformers/all-MiniLM-L6-v2"),
    "minilm-l12": lambda: ST("all-MiniLM-L12-v2", "sentence-transformers/all-MiniLM-L12-v2"),
    "bge-small": lambda: ST("bge-small-en-v1.5", "BAAI/bge-small-en-v1.5"),
    # Gemma license must be accepted on huggingface.co and `huggingface-cli login` run first.
    "embeddinggemma": lambda: ST("embeddinggemma-300m", "google/embeddinggemma-300m", "Classification"),
}


def make_encoder(key):
    if key in ENCODERS:
        return ENCODERS[key]()
    if key.startswith("hf:"):
        return ST(key[3:], key[3:])
    raise SystemExit(f"unknown encoder {key!r}; choose from {list(ENCODERS)} or hf:<model id>")


def encode_cached(enc, texts, cache_dir: Path, tag: str):
    """Encode with an on-disk cache keyed by encoder + texts."""
    h = hashlib.sha1(("\n".join(texts) + "\x00" + enc.name + tag).encode()).hexdigest()[:16]
    f = cache_dir / f"{enc.name}-{tag}-{h}.npy"
    if f.exists():
        ms_file = f.with_suffix(".ms")
        ms = float(ms_file.read_text()) if ms_file.exists() else None
        return np.load(f), ms
    t0 = time.perf_counter()
    enc.encode(texts[:8])  # warm-up, not timed
    t1 = time.perf_counter()
    Z = enc.encode(texts)
    dt = time.perf_counter() - t1
    cache_dir.mkdir(parents=True, exist_ok=True)
    np.save(f, Z)
    ms = dt * 1000.0 / max(len(texts), 1)
    f.with_suffix(".ms").write_text(str(ms))
    return Z, ms


# --------------------------------------------------------------------------- context


def neighbours(blocks):
    """For each block, list of (index, distance) inside the same doc within +-W later."""
    by_doc = {}
    for i, b in enumerate(blocks):
        by_doc.setdefault(b.doc, []).append(i)
    return by_doc


def context_matrix(E, blocks, strategy, W=4, k=3, delta=0.05, seed=0, Ewin=None):
    """Context vector per block. Uses only embeddings (never labels)."""
    if strategy == "none":
        return np.zeros_like(E)
    if strategy == "textwin":
        return Ewin
    rng = np.random.default_rng(seed)
    C = np.zeros_like(E)
    by_doc = neighbours(blocks)
    for idxs in by_doc.values():
        for a, i in enumerate(idxs):
            lo, hi = max(0, a - W), min(len(idxs), a + W + 1)
            cand = [(idxs[c], abs(c - a)) for c in range(lo, hi) if c != a]
            if strategy == "adjacent":
                cand = [x for x in cand if x[1] == 1]
                chosen, w = cand, None
            elif strategy == "window":
                chosen, w = cand, None
            elif strategy == "related":
                # rank by similarity; similarities closer than `delta` count as tied
                # and are resolved by distance in the text (deterministic).
                sims = [(float(E[i] @ E[j]), j, d) for j, d in cand]
                sims.sort(key=lambda s: (-np.floor(s[0] / delta), s[2], s[1]))
                top = sims[:k]
                chosen = [(j, d) for _, j, d in top]
                w = np.array([max(s, 0.0) + 1e-6 for s, _, _ in top])
            elif strategy == "random":
                if cand:
                    pick = rng.choice(len(cand), size=min(k, len(cand)), replace=False)
                    chosen = [cand[p] for p in pick]
                else:
                    chosen = []
                w = None
            else:
                raise SystemExit(f"unknown strategy {strategy}")
            if chosen:
                M = np.stack([E[j] for j, _ in chosen])
                C[i] = (M * (w[:, None] / w.sum())).sum(0) if w is not None else M.mean(0)
    return _norm(C) * (np.linalg.norm(C, axis=1, keepdims=True) > 0)


def window_text_embeddings(enc, blocks, cache_dir):
    """Text-level context: encode previous + this + next block as one input."""
    texts = []
    for i, b in enumerate(blocks):
        parts = []
        if b.pos > 0:
            parts.append(plain(blocks[i - 1].text))
        parts.append(plain(b.text))
        if b.pos < b.n_in_doc - 1:
            parts.append(plain(blocks[i + 1].text))
        texts.append("\n".join(parts))
    Z, _ = encode_cached(enc, texts, cache_dir, "win")
    return Z


# --------------------------------------------------------------------------- eval


def build_X(E, C, F, use_fmt, strategy, combine="concat2"):
    """concat2 = [E, C]; concat3 = [E, C, E*C]; add = E + C (same width as E)."""
    if strategy == "none":
        parts = [E]
    elif combine == "concat3":
        parts = [E, C, E * C]
    elif combine == "add":
        parts = [E + C]
    else:
        parts = [E, C]
    if use_fmt:
        parts.append(F)
    return np.hstack(parts)


def folds_for(blocks, n_splits, seed):
    docs = sorted({b.doc for b in blocks})
    rng = np.random.default_rng(seed)
    rng.shuffle(docs)
    fold_of = {d: i % n_splits for i, d in enumerate(docs)}
    return np.array([fold_of[b.doc] for b in blocks])


def oof_probs(X, Y, mask, fold, C_reg):
    P = np.zeros(Y.shape, dtype=np.float64)
    for f in sorted(set(fold)):
        tr = (fold != f) & mask
        te = (fold == f) & mask
        if te.sum() == 0 or tr.sum() == 0:
            continue
        sc = StandardScaler().fit(X[tr])
        Xtr, Xte = sc.transform(X[tr]), sc.transform(X[te])
        for j in range(Y.shape[1]):
            y = Y[tr, j]
            if y.sum() == 0 or y.sum() == len(y):
                P[te, j] = float(y.mean())
                continue
            clf = LogisticRegression(C=C_reg, class_weight="balanced", max_iter=3000)
            clf.fit(Xtr, y)
            P[te, j] = clf.predict_proba(Xte)[:, 1]
    return P


def score(P, Y, mask, thr=0.5):
    f1s, aps = [], []
    for j in range(Y.shape[1]):
        y = Y[mask, j]
        if y.sum() == 0:
            continue
        p = P[mask, j]
        f1s.append(f1_score(y, (p >= thr).astype(int), zero_division=0))
        aps.append(average_precision_score(y, p))
    return float(np.mean(f1s)), float(np.mean(aps))


def per_label_f1(P, Y, mask, thr=0.5):
    out = {}
    for j, lab in enumerate(LABELS):
        y = Y[mask, j]
        if y.sum():
            out[lab] = f1_score(y, (P[mask, j] >= thr).astype(int), zero_division=0)
    return out


def run_config(E, Ewin, blocks, Y, mask, F, strategy, use_fmt, repeats, n_splits, C_reg, W, k, combine="concat2"):
    f1s, aps, last_P = [], [], None
    for r in range(repeats):
        Cm = context_matrix(E, blocks, strategy, W=W, k=k, seed=r, Ewin=Ewin)
        X = build_X(E, Cm, F, use_fmt, strategy, combine)
        fold = folds_for(blocks, n_splits, seed=r)
        P = oof_probs(X, Y, mask, fold, C_reg)
        f1, ap = score(P, Y, mask)
        f1s.append(f1)
        aps.append(ap)
        last_P = P
    return {
        "f1": statistics.mean(f1s), "f1_sd": statistics.pstdev(f1s),
        "ap": statistics.mean(aps), "ap_sd": statistics.pstdev(aps),
        "per_label": per_label_f1(last_P, Y, mask),
    }


def random_instability(E, blocks, Y, mask, F, n_splits, C_reg, W, k, combine="concat2", seeds=(0, 1, 2)):
    """Same folds, different random contexts: how often do predictions flip?"""
    fold = folds_for(blocks, n_splits, seed=0)
    preds = []
    for s in seeds:
        Cm = context_matrix(E, blocks, "random", W=W, k=k, seed=s)
        X = build_X(E, Cm, F, True, "random", combine)
        preds.append((oof_probs(X, Y, mask, fold, C_reg) >= 0.5)[mask])
    diffs = [np.mean(preds[a] != preds[b]) for a in range(len(preds)) for b in range(a + 1, len(preds))]
    return float(np.mean(diffs))


# --------------------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", nargs="+", default=[str(HERE / "data" / "notes.txt")])
    ap.add_argument("--encoders", nargs="+", default=["tfidf"])
    ap.add_argument("--strategies", nargs="+",
                    default=["none", "adjacent", "window", "related", "random", "textwin"])
    ap.add_argument("--combine", nargs="+", default=["concat2"], choices=["concat2", "concat3", "add"],
                    help="how context joins the features (concat2=[E,C], concat3=[E,C,E*C], add=E+C)")
    ap.add_argument("--repeats", type=int, default=3, help="repeats of grouped CV with different splits")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--C", type=float, default=0.1, help="logistic regression C (after standardising)")
    ap.add_argument("--window", type=int, default=4, help="context window, blocks each side")
    ap.add_argument("--k", type=int, default=3, help="context blocks used by related/random")
    ap.add_argument("--features", choices=["harness", "shared"], default="harness",
                    help="harness: the original 10 features; shared: classify.features v2 (what the app uses)")
    ap.add_argument("--cache", default=str(HERE / ".cache"))
    ap.add_argument("--out", default=str(HERE / "results"))
    args = ap.parse_args()

    blocks = parse_files(args.data)
    Y = np.array([[int(l in b.labels) for l in LABELS] for b in blocks])
    mask = np.array([b.labeled for b in blocks])
    F = shared_feature_matrix(blocks) if args.features == "shared" else np.stack([format_features(b) for b in blocks])
    n_docs = len({b.doc for b in blocks})
    print(f"data: {len(blocks)} blocks in {n_docs} notes ({int(mask.sum())} labelled)")
    print("positives per label:", {l: int(Y[mask, j].sum()) for j, l in enumerate(LABELS)})
    if int(mask.sum()) < 400:
        print("NOTE: small dataset, so differences of a few points are noise. "
              "Add your own notes (import_notes.py) before trusting small gaps.\n")

    results = []

    # Rules baseline (no training)
    Pr = rules_predict(blocks)
    f1r = [f1_score(Y[mask, j], Pr[mask, j], zero_division=0) for j in range(len(LABELS)) if Y[mask, j].sum()]
    results.append({"encoder": "(rules)", "strategy": "-", "fmt": "-", "f1": float(np.mean(f1r)),
                    "f1_sd": 0.0, "ap": float("nan"), "ap_sd": 0.0, "ms_per_block": 0.0, "params_m": 0,
                    "per_label": {l: f1_score(Y[mask, j], Pr[mask, j], zero_division=0)
                                  for j, l in enumerate(LABELS) if Y[mask, j].sum()}})

    # Formatting-only baseline
    fo = []
    for r in range(args.repeats):
        P = oof_probs(F, Y, mask, folds_for(blocks, args.folds, r), args.C)
        fo.append(score(P, Y, mask))
    results.append({"encoder": "(format only)", "strategy": "-", "fmt": "yes",
                    "f1": statistics.mean(x[0] for x in fo), "f1_sd": statistics.pstdev(x[0] for x in fo),
                    "ap": statistics.mean(x[1] for x in fo), "ap_sd": statistics.pstdev(x[1] for x in fo),
                    "ms_per_block": 0.0, "params_m": 0, "per_label": {}})

    texts = [plain(b.text) for b in blocks]
    cache = Path(args.cache)
    flips = {}
    for key in args.encoders:
        enc = make_encoder(key)
        print(f"\n== {enc.name}: loading ...", flush=True)
        t0 = time.perf_counter()
        try:
            enc.load(texts)
        except Exception as e:  # network, licence, missing package
            print(f"   skipped ({type(e).__name__}: {e})")
            continue
        load_s = time.perf_counter() - t0
        E, ms = encode_cached(enc, texts, cache, "u")
        info = enc.info()
        print(f"   load {load_s:.1f}s, dim {E.shape[1]}, params {info['params_m']}M, "
              f"{'n/a' if ms is None else f'{ms:.2f} ms/block'}", flush=True)
        Ewin = window_text_embeddings(enc, blocks, cache) if "textwin" in args.strategies else None
        grid = []
        for s_ in args.strategies:
            for c_ in (["-"] if s_ == "none" else args.combine):
                grid.append((s_, c_, True))
        grid.append(("none", "-", False))
        for strat, comb, use_fmt in grid:
            res = run_config(E, Ewin, blocks, Y, mask, F, strat, use_fmt, args.repeats,
                             args.folds, args.C, args.window, args.k, comb if comb != "-" else "concat2")
            label = strat if comb in ("-", args.combine[0]) and len(args.combine) == 1 else (strat if comb == "-" else f"{strat}+{comb}")
            res.update({"encoder": enc.name, "strategy": label, "fmt": "yes" if use_fmt else "no",
                        "ms_per_block": ms if ms is not None else float("nan"),
                        "params_m": info["params_m"]})
            results.append(res)
            print(f"   {label:17s} fmt={res['fmt']:3s}  F1 {res['f1']:.3f}  AP {res['ap']:.3f}", flush=True)
        if "random" in args.strategies:
            flips[enc.name] = random_instability(E, blocks, Y, mask, F, args.folds, args.C, args.window, args.k, args.combine[0])

    # ---- report
    lines = ["| encoder | context | format feats | macro-F1 | macro-AP | ms/block | params (M) |",
             "|---|---|---|---|---|---|---|"]
    for r in results:
        ap_s = "-" if r["ap"] != r["ap"] else f"{r['ap']:.3f} ±{r['ap_sd']:.3f}"
        ms = "-" if (r["ms_per_block"] != r["ms_per_block"] or not r["ms_per_block"]) else f"{r['ms_per_block']:.2f}"
        lines.append(f"| {r['encoder']} | {r['strategy']} | {r['fmt']} | "
                     f"{r['f1']:.3f} ±{r['f1_sd']:.3f} | {ap_s} | {ms} | {r['params_m'] if r['params_m'] is not None else '-'} |")
    report = "\n".join(lines)
    if flips:
        report += "\n\nRandom-context instability (share of (block, label) predictions that change " \
                  "between random seeds; 0 = deterministic):\n"
        report += "\n".join(f"  {k}: {v:.3f}" for k, v in flips.items())
    print("\n" + report)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.md").write_text(report + "\n", encoding="utf-8")
    (out / "results.json").write_text(json.dumps(
        {"args": vars(args), "n_blocks": len(blocks), "results": results, "random_flip_rate": flips},
        indent=2, default=lambda o: None), encoding="utf-8")
    print(f"\nsaved {out/'results.md'} and {out/'results.json'}")


if __name__ == "__main__":
    sys.exit(main())
