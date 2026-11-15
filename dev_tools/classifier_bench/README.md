# Note-line classifier: benchmark kit

Question this answers: *can a frozen small encoder plus a tiny logistic head label note
lines (definition, key point, action, question, example, warning), and does adding context
from neighbouring lines help?*

## Run it

```
pip install -r requirements.txt
python test_bench.py                       # 10 tests of the context/fold logic
python bench.py --encoders tfidf           # offline smoke test, no downloads
python bench.py --encoders potion-8m potion-32m minilm-l6 bge-small
python bench.py --encoders embeddinggemma  # needs: accept the Gemma licence on huggingface.co,
                                           #        then `huggingface-cli login`
```

Useful options: `--combine concat2 concat3 add` (how context joins the features),
`--strategies none related window` (subset), `--repeats 1` (faster), `--k`, `--window`, `--C`.
Any sentence-transformers model works: `--encoders hf:sentence-transformers/all-mpnet-base-v2`.

Output: a table in the terminal plus `results/results.md` and `results/results.json`.
Embeddings are cached in `.cache/` (delete it to re-time). **ms/block is measured on your CPU
at first encode only**, so read it from a fresh run.

## What the rows mean

| Row | Meaning |
|---|---|
| `(rules)` | regexes only, no training. The baseline a model has to beat. |
| `(format only)` | logistic head on heading/bold/checkbox/`?`/length/position features alone |
| `none` | the block's own embedding (+ format features) |
| `adjacent` | + mean of the blocks directly above and below |
| `window` | + mean of all blocks within ±4 |
| `related` | + the 3 most similar blocks in ±4. Similarities within 0.05 count as tied and the nearer block wins (deterministic). |
| `random` | + 3 random blocks in ±4 (seeded). Shown to measure the cost of randomness; see the instability line. |
| `textwin` | context as text: encode previous+this+next as one input (costs one more encode per block) |
| `none`, format `no` | embedding only, to show how much the format features add |

Scores are macro-F1 at threshold 0.5 and macro average-precision (threshold-free), mean ± sd over
repeated grouped 5-fold CV (a whole note is always in one fold).

## Caveats (read before trusting a number)

* **The seed dataset (`data/notes.txt`, 31 notes, 268 lines) was written by Claude, and it
  contains obvious wording cues** ("for example", "Don't", "?"). That inflates the rules
  baseline and TF-IDF-like methods. Real notes are messier. Treat the seed set as a smoke
  test and add your own notes.
* With ~270 lines, gaps of a few points are noise (see the ± columns).
* The `tfidf` encoder is only an offline stand-in. Its numbers say nothing about real encoders.
* Not included: late-chunking style pooling, ONNX/int8 timing, user-correction training.

## Adding your own notes

```
python import_notes.py ~/notes/*.md --prelabel > data/mine.txt
```
Every line starts as `?` (ignored). Replace it with labels for each line you review
(`def key act q ex warn`, comma separated, or `-` for none). `--prelabel` writes rule guesses as
`?:def,key`, which are still ignored until you remove the `?:`. A JSON export is also accepted
(heuristic, untested against a real Quick Notes export). Then:

```
python bench.py --encoders minilm-l6 potion-32m --data data/notes.txt data/mine.txt
```
Aim for 100+ reviewed lines of your own before drawing conclusions.
