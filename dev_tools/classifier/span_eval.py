"""Compare ways of labelling INSIDE a block, on the span dev set.

    python span_eval.py --encoder onnx --model M.onnx --vocab vocab.txt
    python span_eval.py --encoder fake            # offline smoke test, numbers are meaningless

Methods
  block-rules    today's overlay: the rules label the whole block
  seg-rules      the rules applied per clause, plus bold phrases
  seg-block      clause head trained on BLOCK labels only (notes.txt, single-clause blocks)
  word-mil       word head trained on BLOCK labels only (notes.txt), multiple-instance
  seg-gold       clause head trained on gold spans (cross-validated by note on spans.txt)
  word-gold      word head trained on gold spans (cross-validated)
  *+rules        the head's spans united with the rule spans
Scores are word-level F1 per label (macro over labels that occur), span F1 at IoU 0.5, and
the precision of 'any highlight' (is the highlighted text worth highlighting at all).
"""
from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)

from classify.markup import from_markup  # noqa: E402
from classify.rules import rule_hits  # noqa: E402
from classify.segment import segment  # noqa: E402
from classify.span_head import segment_features, word_features  # noqa: E402
from classify.span_markup import load_span_file  # noqa: E402
from classify.span_rules import rule_spans  # noqa: E402
from classify.spans import DecodeConfig, SpanScores, decode_label, merge_spans, word_label_flags  # noqa: E402
from classify.token_encoder import FakeTokenEncoder, OnnxTokenEncoder  # noqa: E402
from classify.types import LABELS, Span  # noqa: E402
from span_train import fit_logistic, fit_mil  # noqa: E402

DATA = os.path.join(HERE, "..", "classifier_bench", "data")


class Item:
    def __init__(self, info, gold, enc, note):
        self.info, self.gold, self.enc, self.note = info, gold, enc, note
        self.segs = segment(info.text)
        self.rules = rule_spans(info, self.segs)


def load_block_labelled(path: str):
    """notes.txt: ``labels | text`` lines -> [(BlockInfo, label set, note name)]."""
    out, name, lines, labels = [], "", [], []

    def flush():
        infos = from_markup([l for l in lines])
        if len(infos) != len(labels):          # a line that cleans to nothing: skip this note
            return
        out.extend((i, l, name) for i, l in zip(infos, labels))

    for raw in open(path, encoding="utf-8").read().splitlines():
        if not raw.strip() or raw.startswith("//"):
            continue
        if raw.startswith("==="):
            if lines:
                flush()
            name, lines, labels = raw[3:].strip(), [], []
            continue
        head, _, text = raw.partition("|")
        lab = head.strip()
        labels.append(set() if lab in ("-", "") else {x.strip() for x in lab.split(",") if x.strip() in LABELS})
        lines.append(text.strip())
    if lines:
        flush()
    return out


def encode_items(encoder, items_info):
    texts = [i.text for i in items_info]
    out = []
    for k in range(0, len(texts), 32):
        out.extend(encoder.encode(texts[k:k + 32]))
    return out


def y_words(item: Item) -> np.ndarray:
    return np.stack([word_label_flags(item.info.text, item.gold, l) for l in LABELS], axis=1).astype(np.float32) \
        if item.enc.words else np.zeros((0, len(LABELS)), dtype=np.float32)


def y_segments(item: Item) -> np.ndarray:
    rows = []
    for seg in item.segs:
        row = []
        for l in LABELS:
            covered = sum(max(0, min(s.end, seg.end) - max(s.start, seg.start)) for s in item.gold if s.label == l)
            row.append(1.0 if covered / max(seg.end - seg.start, 1) >= 0.5 else 0.0)
        rows.append(row)
    return np.array(rows, dtype=np.float32).reshape(len(item.segs), len(LABELS))


def spans_from_seg_head(item: Item, head, thr: float, ctx: bool) -> List[Span]:
    if not item.segs:
        return []
    P = head.proba(segment_features(item.info, item.enc, item.segs, ctx))
    spans = [Span(s.start, s.end, l, float(P[i, k])) for i, s in enumerate(item.segs)
             for k, l in enumerate(LABELS) if P[i, k] >= thr]
    return merge_spans(item.info.text, spans)


def spans_from_word_head(item: Item, head, thr: float, ctx: bool, snap=True, grow=False) -> List[Span]:
    """``grow``: a single confident word is enough and the span grows to its whole clause
    (the word head acts as a clause detector with max-pooling; what MIL training localises
    is the trigger, not the extent)."""
    if not item.enc.words:
        return []
    P = head.proba(word_features(item.info, item.enc, item.segs, ctx))
    cfg = DecodeConfig(high=thr, low=max(thr - 0.15, 0.2), snap=snap,
                       **({"min_words": 1, "snap_cover": 0.01} if grow else {}))
    spans = []
    for k, l in enumerate(LABELS):
        spans.extend(decode_label(item.info.text, P[:, k], l, item.segs, cfg))
    return spans


def union(item: Item, spans: List[Span]) -> List[Span]:
    return merge_spans(item.info.text, list(spans) + list(item.rules))


def score(items: List[Item], predict) -> SpanScores:
    sc = SpanScores()
    for it in items:
        sc.add_block(it.info.text, it.gold, predict(it))
    return sc


def row(name: str, sc: SpanScores) -> str:
    s = sc.summary()
    return (f"{name:<22} wordF1 {s['word_macro_f1']:.3f}  P {s['word_micro_p']:.3f}  R {s['word_micro_r']:.3f}"
            f"  spanF1 {s['span_macro_f1']:.3f}  blockF1 {s['block_macro_f1']:.3f}  anyP {s['any_word_p']:.3f}")


def per_label(sc: SpanScores) -> str:
    return "   " + "  ".join(f"{l}:{sc.words[l].f1:.2f}({sc.words[l].support})" for l in LABELS)


def folds(items: List[Item], k: int = 5):
    names = sorted({i.note for i in items})
    for f in range(k):
        test = {n for j, n in enumerate(names) if j % k == f}
        yield [i for i in items if i.note not in test], [i for i in items if i.note in test]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--encoder", choices=["onnx", "fake"], default="fake")
    ap.add_argument("--model")
    ap.add_argument("--vocab")
    ap.add_argument("--thr", type=float, nargs="+", default=[0.5, 0.7])
    ap.add_argument("--ctx", type=int, default=1, help="1: add the block's pooled vector to every word / clause")
    args = ap.parse_args()
    encoder = OnnxTokenEncoder(args.model, args.vocab) if args.encoder == "onnx" else FakeTokenEncoder()
    ctx = bool(args.ctx)

    span_notes = load_span_file(os.path.join(DATA, "spans.txt"))
    infos = [(i, g, n.name) for n in span_notes for i, g in n.blocks]
    encs = encode_items(encoder, [i for i, _, _ in infos])
    items = [Item(i, g, e, n) for (i, g, n), e in zip(infos, encs)]
    print(f"span set: {len(items)} blocks, {len(span_notes)} notes; encoder {args.encoder}\n")

    print(row("block-rules (today)", score(items, lambda it: [
        Span(0, len(it.info.text), l) for l, h in rule_hits(it.info).items() if h])))
    sc = score(items, lambda it: it.rules)
    print(row("seg-rules", sc)); print(per_label(sc))

    # --- trained on block labels only (the realistic start: no span annotation) ---
    blk = load_block_labelled(os.path.join(DATA, "notes.txt"))
    benc = encode_items(encoder, [i for i, _, _ in blk])
    bitems = [Item(i, set(), e, n) for (i, _, n), e in zip(blk, benc)]
    Yb = np.array([[1.0 if l in labs else 0.0 for l in LABELS] for _, labs, _ in blk], dtype=np.float32)
    print(f"\nblock-label training set: {len(blk)} blocks")
    single = [k for k, it in enumerate(bitems) if len(it.segs) == 1]
    Xs = np.concatenate([segment_features(bitems[k].info, bitems[k].enc, bitems[k].segs, ctx) for k in single])
    seg_block = fit_logistic(Xs, Yb[single])
    wx = [word_features(it.info, it.enc, it.segs, ctx) for it in bitems]
    word_mil = fit_mil(wx, Yb)
    for thr in args.thr:
        for name, fn in (("seg-block", lambda it: spans_from_seg_head(it, seg_block, thr, ctx)),
                         ("word-mil", lambda it: spans_from_word_head(it, word_mil, thr, ctx)),
                         ("word-mil (no snap)", lambda it: spans_from_word_head(it, word_mil, thr, ctx, snap=False)),
                         ("word-mil grow", lambda it: spans_from_word_head(it, word_mil, thr, ctx, grow=True)),
                         ("word-mil grow+rules", lambda it: union(it, spans_from_word_head(it, word_mil, thr, ctx, grow=True))),
                         ("seg-block+rules", lambda it: union(it, spans_from_seg_head(it, seg_block, thr, ctx)))):
            sc = score(items, fn)
            print(row(f"{name} @{thr}", sc)); print(per_label(sc))

    # --- trained on gold spans, cross-validated by note ---
    print("\ncross-validated on gold spans (5 folds by note)")
    for thr in args.thr:
        res: Dict[str, SpanScores] = {k: SpanScores() for k in ("seg-gold", "word-gold", "word-gold+rules", "seg-gold+rules")}
        for train, test in folds(items):
            sx = np.concatenate([segment_features(i.info, i.enc, i.segs, ctx) for i in train if i.segs])
            sy = np.concatenate([y_segments(i) for i in train if i.segs])
            sh = fit_logistic(sx, sy)
            wxs = np.concatenate([word_features(i.info, i.enc, i.segs, ctx) for i in train if i.enc.words])
            wys = np.concatenate([y_words(i) for i in train if i.enc.words])
            wh = fit_logistic(wxs, wys)
            for it in test:
                a = spans_from_seg_head(it, sh, thr, ctx)
                b = spans_from_word_head(it, wh, thr, ctx)
                res["seg-gold"].add_block(it.info.text, it.gold, a)
                res["word-gold"].add_block(it.info.text, it.gold, b)
                res["seg-gold+rules"].add_block(it.info.text, it.gold, union(it, a))
                res["word-gold+rules"].add_block(it.info.text, it.gold, union(it, b))
        for k, sc in res.items():
            print(row(f"{k} @{thr}", sc)); print(per_label(sc))


if __name__ == "__main__":
    main()
