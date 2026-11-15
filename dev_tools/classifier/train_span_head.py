"""Train the word head from BLOCK labels and write a model folder the app can load.

    python train_span_head.py --model all-MiniLM-L6-v2-q8.onnx --vocab vocab.txt \
        --labelled ../classifier_bench/data/notes.txt [more block-label files ...] \
        --spans ../classifier_bench/data/spans.txt --out ./note-classifier

Block-label files use the ``labels | text`` format of notes.txt (your own reviewed notes go
here: ``data/mine.txt``). ``--spans`` files (span markup) are added as block labels too, since
a block with a span of a label has that label. The head learns WHICH WORDS carry a label from
block labels alone (multiple-instance); no span annotation is needed. At serve time the engine
grows the confident words to their clause and unites the result with the rules (see
span_engine.py). Copy the output folder to resources/models/note-classifier/ (gitignored) or
point QUICKNOTES_CLASSIFIER_DIR at it.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)

from classify.features import FEATURES_VERSION  # noqa: E402
from classify.segment import segment  # noqa: E402
from classify.span_head import SPAN_FEATURES_VERSION, word_features  # noqa: E402
from classify.span_markup import load_span_file  # noqa: E402
from classify.token_encoder import OnnxTokenEncoder  # noqa: E402
from classify.types import LABELS  # noqa: E402
from span_eval import encode_items, load_block_labelled  # noqa: E402
from span_train import fit_mil  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="int8 ONNX encoder (last_hidden_state output)")
    ap.add_argument("--vocab", required=True, help="tokenizer.json or a BERT vocab.txt")
    ap.add_argument("--labelled", nargs="*", default=[], help="block-label files (labels | text)")
    ap.add_argument("--spans", nargs="*", default=[], help="span-markup files")
    ap.add_argument("--out", required=True)
    ap.add_argument("--threshold", type=float, default=0.3)
    ap.add_argument("--no-context", action="store_true")
    args = ap.parse_args()
    use_context = not args.no_context

    blocks, labels = [], []
    for path in args.labelled:
        for info, labs, _ in load_block_labelled(path):
            blocks.append(info)
            labels.append(labs)
    for path in args.spans:
        for note in load_span_file(path):
            for info, spans in note.blocks:
                blocks.append(info)
                labels.append({s.label for s in spans})
    if not blocks:
        sys.exit("no training data given")
    encoder = OnnxTokenEncoder(args.model, args.vocab, threads=2)
    encoded = encode_items(encoder, blocks)
    X = [word_features(b, e, segment(b.text), use_context) for b, e in zip(blocks, encoded)]
    Y = np.array([[1.0 if l in labs else 0.0 for l in LABELS] for labs in labels], dtype=np.float32)
    print(f"{len(blocks)} blocks; positives per label:",
          {l: int(Y[:, k].sum()) for k, l in enumerate(LABELS)})
    head = fit_mil(X, Y)

    os.makedirs(args.out, exist_ok=True)
    head.save(os.path.join(args.out, "span_head.npz"))
    shutil.copy(args.model, os.path.join(args.out, os.path.basename(args.model)))
    shutil.copy(args.vocab, os.path.join(args.out, os.path.basename(args.vocab)))
    manifest = {
        "format": 1, "features_version": FEATURES_VERSION, "span_features_version": SPAN_FEATURES_VERSION,
        "encoder": {"file": os.path.basename(args.model), "tokenizer": os.path.basename(args.vocab), "max_len": 128},
        "labels": list(LABELS), "use_context": use_context,
        "thresholds": {l: args.threshold for l in LABELS}, "modes": {l: "both" for l in LABELS},
        "trained_on": {"blocks": len(blocks), "positives": {l: int(Y[:, k].sum()) for k, l in enumerate(LABELS)}},
    }
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2)
    print("wrote", args.out)


if __name__ == "__main__":
    main()
