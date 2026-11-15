#!/usr/bin/env python3
"""Turn your own notes into the labelling format used by bench.py.

    python import_notes.py ~/notes/*.txt ~/notes/*.md  > data/mine.txt
    python import_notes.py export.json                 > data/mine.txt   (heuristic, see below)
    python import_notes.py notes/*.txt --prelabel      > data/mine.txt

Every line comes out as `? | text`, which bench.py IGNORES. Edit the `?` to real labels
(def key act q ex warn, comma separated, or `-` for none) for each line you review.
--prelabel writes the rule-based guess as `?:def,key | text`: still ignored until you
remove the `?:`, so a guess can never sneak into the training data unreviewed.

Inputs: .txt / .md (one block per non-empty line; '# ' headings and '- ' bullets kept),
or a JSON export containing objects with a "content_html" or "plain_text" field
(searched recursively). HTML handling is a heuristic written without a real Quick
Notes export to test against; check the output before labelling.
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench  # noqa: E402


def html_to_lines(h: str):
    h = re.sub(r"(?is)<(script|style|head).*?</\1>", "", h)
    h = re.sub(r"(?i)<li[^>]*>", "\n- ", h)
    h = re.sub(r"(?i)<h[1-6][^>]*>", "\n# ", h)
    h = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", h)
    # bold: spans with font-weight 600/700 or <b>/<strong>
    h = re.sub(r"(?is)<span[^>]*font-weight:\s*(?:600|700|bold)[^>]*>(.*?)</span>", r"**\1**", h)
    h = re.sub(r"(?is)<(b|strong)>(.*?)</\1>", r"**\2**", h)
    h = re.sub(r"(?s)<[^>]+>", "", h)
    out = []
    for line in html.unescape(h).splitlines():
        line = line.strip()
        if line:
            out.append(line)
    return out


def find_notes(obj):
    if isinstance(obj, dict):
        if "content_html" in obj or "plain_text" in obj:
            yield obj
        for v in obj.values():
            yield from find_notes(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from find_notes(v)


def docs_from(path: Path):
    if path.suffix.lower() == ".json":
        for i, n in enumerate(find_notes(json.loads(path.read_text(encoding="utf-8")))):
            lines = html_to_lines(n["content_html"]) if n.get("content_html") else \
                [l.strip() for l in (n.get("plain_text") or "").splitlines() if l.strip()]
            if lines:
                yield f"{path.stem} #{i}", lines
    else:
        lines = [l.rstrip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if lines:
            yield path.stem, lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--prelabel", action="store_true")
    a = ap.parse_args()
    for f in a.files:
        for name, lines in docs_from(Path(f)):
            print(f"=== {name}")
            for line in lines:
                tag = "?"
                if a.prelabel:
                    stub = bench.Block(0, 0, 1, line, set(), True)
                    guess = bench.rules_predict([stub])[0]
                    names = [l for l, v in zip(bench.LABELS, guess) if v]
                    tag = "?:" + ",".join(names) if names else "?"
                print(f"{tag} | {line}")


if __name__ == "__main__":
    main()
