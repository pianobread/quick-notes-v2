#!/usr/bin/env python3
"""Validate ``ratex_layout_json`` output (JSON Lines on stdin or in files).

Usage:
    layout_dump | python3 check_layout_json.py
    layout_dump --file corpus.txt 2>/dev/null | python3 check_layout_json.py --summary
    python3 check_layout_json.py dump.jsonl

Hard errors (exit status 1):
  * schema: missing / wrongly typed fields, unknown kind
  * a ``src``/``content`` range outside [0, length] or with start > end
  * ``content`` not inside ``src``
  * a node with a src that is not inside its nearest src-bearing ancestor
  * children rectangles outside their parent's rectangle (EPS tolerance;
    boxes that legitimately overflow -- see OVERFLOW_OK -- are warnings)
  * sibling ``row`` items whose source ranges overlap, or whose source order
    contradicts their left-to-right order
  * a ``macro`` field that is malformed, names a macro that is not at its call
    range, or whose argument interiors are not inside the call, in order
Warnings are printed only with --verbose and counted in --summary.
"""
from __future__ import annotations

import argparse
import json
import sys

EPS = 1e-6
# Tolerance for "inside the parent rectangle". Scripts and accents can poke
# a hair outside their parent's nominal box because TeX boxes are nominal.
RECT_EPS = 0.02

KINDS = {
    "row", "vbox", "glyph", "glyph-run", "rule", "kern", "fraction", "supsub",
    "oplimits", "radical", "accent", "leftright", "array", "cell", "path",
    "framed", "raisebox", "scaled", "angl", "overline", "underline",
    "prooftree", "empty",
}
ROLES = {
    "root", "numerator", "denominator", "radicand", "index", "base",
    "superscript", "subscript", "inner", "left-delim", "right-delim",
    "accent", "cell", "body",
}
NUM = (int, float)

# Parse nodes whose box legitimately overflows / overlaps its parent
# (zero-width laps, smash, phantom-ish tricks).
OVERFLOW_OK = {"lap", "smash", "mathchoice", "rlap", "llap", "clap", "raisebox",
               "vcenter", "enclose", "hbox", "text", "accent", "accentUnder"}


class Report:
    def __init__(self, label: str):
        self.label = label
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, path: str, msg: str):
        self.errors.append(f"{path}: {msg}")

    def warn(self, path: str, msg: str):
        self.warnings.append(f"{path}: {msg}")


def _is_range(v, length):
    return (isinstance(v, list) and len(v) == 2 and all(isinstance(i, int) for i in v)
            and 0 <= v[0] <= v[1] <= length)


def check_document(doc: dict, label: str = "") -> Report:
    rep = Report(label or doc.get("latex", "?"))
    for key, typ in (("version", int), ("latex", str), ("length", int),
                     ("px_per_em", NUM), ("padding", NUM), ("width", NUM),
                     ("height", NUM), ("depth", NUM), ("baseline", NUM),
                     ("svg", dict), ("root", dict)):
        if key not in doc or not isinstance(doc[key], typ):
            rep.err("doc", f"missing or mistyped field {key!r}")
            return rep
    if doc["version"] != 1:
        rep.err("doc", f"unsupported version {doc['version']}")
    if doc["length"] != len(doc["latex"]):
        rep.err("doc", f"length {doc['length']} != len(latex) {len(doc['latex'])}")
    if abs(doc["baseline"] - doc["height"]) > EPS:
        rep.err("doc", "baseline != height")
    exp_w = doc["width"] * doc["px_per_em"] + 2 * doc["padding"]
    exp_h = (doc["height"] + doc["depth"]) * doc["px_per_em"] + 2 * doc["padding"]
    if abs(doc["svg"]["width"] - exp_w) > 1e-6 or abs(doc["svg"]["height"] - exp_h) > 1e-6:
        rep.err("doc", "svg size inconsistent with em size")

    root = doc["root"]
    # root rect should be (about) the whole equation
    if abs(root.get("x", 0)) > RECT_EPS:
        rep.warn("root", f"root x={root.get('x')} not 0")
    _check_node(root, "root", doc, rep, None, None)
    return rep


def _rect(n):
    return n["x"], n["y"], n["x"] + n["w"], n["baseline"] + n["d"]


def _check_node(n, path, doc, rep, parent, src_ancestor):
    length = doc["length"]
    # ---- schema
    for key, typ in (("kind", str), ("tags", list), ("x", NUM), ("y", NUM),
                     ("w", NUM), ("h", NUM), ("d", NUM), ("baseline", NUM),
                     ("scale", NUM), ("children", list)):
        if key not in n or not isinstance(n[key], typ):
            rep.err(path, f"missing or mistyped field {key!r}")
            return
    if n["kind"] not in KINDS:
        rep.err(path, f"unknown kind {n['kind']!r}")
    if "role" in n and n["role"] not in ROLES:
        rep.err(path, f"unknown role {n['role']!r}")
    if n["w"] < -EPS or n["h"] < -EPS and n["kind"] not in ("rule", "kern"):
        rep.warn(path, f"negative size w={n['w']} h={n['h']}")
    if abs(n["y"] + n["h"] - n["baseline"]) > 1e-6:
        rep.err(path, "y + h != baseline")
    if not (n["scale"] > 0):
        rep.err(path, "scale must be > 0")
    if n["kind"] == "glyph" and not isinstance(n.get("char"), str):
        rep.err(path, "glyph without char")
    if n["kind"] == "cell" and not ("row" in n and "col" in n):
        rep.err(path, "cell without row/col")

    # ---- ranges
    src = n.get("src")
    content = n.get("content")
    if src is not None:
        if not _is_range(src, length):
            rep.err(path, f"bad src {src} (length {length})")
            src = None
        elif content is None or not _is_range(content, length):
            rep.err(path, f"bad content {content}")
        elif not (src[0] <= content[0] <= content[1] <= src[1]):
            rep.err(path, f"content {content} not inside src {src}")
    for i, t in enumerate(n["tags"]):
        if not (isinstance(t.get("node"), str) and _is_range(t.get("src"), length)):
            rep.err(path, f"bad tag #{i}: {t}")
    for g in n.get("glyphs", []):
        if g.get("src") is not None and not _is_range(g["src"], length):
            rep.err(path, f"bad glyph src {g}")
    mac = n.get("macro")
    if mac is not None:
        # outermost node of an expanded macro call
        if not (isinstance(mac, dict) and isinstance(mac.get("name"), str)
                and mac["name"].startswith("\\") and _is_range(mac.get("call"), length)
                and isinstance(mac.get("args"), list)):
            rep.err(path, f"bad macro {mac}")
        else:
            call = mac["call"]
            if doc["latex"][call[0]:call[0] + len(mac["name"])] != mac["name"]:
                rep.err(path, f"macro {mac['name']} is not at {call}")
            prev_end = call[0]
            for a in mac["args"]:
                r = a.get("src") if isinstance(a, dict) else None
                if not _is_range(r, length) or r[0] < prev_end or r[1] >= call[1] + 1:
                    rep.err(path, f"bad macro argument {a} in call {call}")
                    break
                if a.get("delim") not in ("{", "[", "("):
                    rep.err(path, f"bad macro argument delimiter {a}")
                    break
                prev_end = r[1]
            if src is not None and src != call:
                rep.err(path, f"macro node src {src} != call {call}")

    if src is not None and src_ancestor is not None:
        a = src_ancestor
        if not (a[0] <= src[0] and src[1] <= a[1]):
            # delimiters / macro-expanded content can legitimately differ
            rep.err(path, f"src {src} outside nearest src ancestor {a}")

    # ---- geometry vs parent
    if parent is not None:
        px0, py0, px1, py1 = _rect(parent)
        cx0, cy0, cx1, cy1 = _rect(n)
        if n["kind"] not in ("kern", "empty") and (n["w"] > 0 or n["h"] + n["d"] > 0):
            out = (cx0 < px0 - RECT_EPS or cy0 < py0 - RECT_EPS
                   or cx1 > px1 + RECT_EPS or cy1 > py1 + RECT_EPS)
            if out:
                tagnodes = {t["node"] for t in parent["tags"]} | {t["node"] for t in n["tags"]}
                msg = (f"child rect ({cx0:.3f},{cy0:.3f},{cx1:.3f},{cy1:.3f}) outside parent "
                       f"({px0:.3f},{py0:.3f},{px1:.3f},{py1:.3f}) [{parent['kind']}>{n['kind']}]")
                neg_kern = parent["kind"] == "row" and any(
                    c["kind"] == "kern" and c["w"] < 0 for c in parent["children"])
                # stretchy arrows / labels (CD, xrightarrow) overhang their limits box
                limits_overhang = parent["kind"] == "oplimits" and n["kind"] in ("path", "row")
                if (tagnodes & OVERFLOW_OK or neg_kern or limits_overhang
                        or parent["kind"] in ("accent", "prooftree", "vbox", "framed")):
                    rep.warn(path, msg)
                else:
                    rep.err(path, msg)

    # ---- sibling checks
    kids = n["children"]
    if n["kind"] == "row":
        prev_src = None
        prev_right = None
        for i, c in enumerate(kids):
            cs = c.get("src")
            if cs is None or c.get("kind") in ("kern", "empty"):
                continue
            if prev_src is not None:
                if cs[0] < prev_src[1] - 0 and not (cs == prev_src):
                    rep.err(f"{path}.children[{i}]", f"source range {cs} overlaps previous sibling {prev_src}")
            if prev_right is not None and c["x"] < prev_right - RECT_EPS and c["w"] > 0:
                rep.warn(f"{path}.children[{i}]", "horizontally overlaps previous sibling (negative kern?)")
            prev_src = cs
            prev_right = c["x"] + c["w"] if c["w"] > 0 else prev_right
    elif n["kind"] in ("fraction", "supsub", "oplimits", "radical", "leftright", "accent"):
        # structural slots must be present and distinct
        roles = [c.get("role") for c in kids]
        need = {"fraction": {"numerator", "denominator"}, "supsub": {"base"},
                "oplimits": {"base"}, "radical": {"radicand"},
                "leftright": {"inner"}, "accent": {"base"}}[n["kind"]]
        if not need <= set(roles):
            rep.err(path, f"{n['kind']} missing slot(s) {need - set(roles)}")
        if len(roles) != len(set(roles)):
            rep.err(path, f"duplicate slot roles {roles}")
        if n["kind"] == "fraction" and "numerator" in roles and "denominator" in roles:
            a = kids[roles.index("numerator")]
            b = kids[roles.index("denominator")]
            if a["baseline"] + a["d"] > b["y"] + RECT_EPS:
                rep.err(path, "numerator overlaps denominator vertically")
    elif n["kind"] == "array":
        seen = set()
        for i, c in enumerate(kids):
            key = (c.get("row"), c.get("col"))
            if key in seen:
                rep.err(path, f"duplicate cell {key}")
            seen.add(key)

    next_anc = src if src is not None else src_ancestor
    for i, c in enumerate(kids):
        _check_node(c, f"{path}.children[{i}]<{c.get('kind')}>", doc, rep, n, next_anc)


def iter_docs(files):
    streams = [open(f, encoding="utf-8") for f in files] if files else [sys.stdin]
    for s in streams:
        for ln, line in enumerate(s, 1):
            line = line.strip()
            if line:
                yield ln, json.loads(line)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--verbose", "-v", action="store_true", help="print warnings too")
    ap.add_argument("--summary", action="store_true", help="only print totals and failing equations")
    args = ap.parse_args(argv)

    n_docs = n_bad = n_warn = 0
    for ln, doc in iter_docs(args.files):
        n_docs += 1
        rep = check_document(doc)
        n_warn += len(rep.warnings)
        if rep.errors:
            n_bad += 1
            print(f"FAIL  {rep.label!r}")
            for e in rep.errors[:6]:
                print("   ", e)
            if len(rep.errors) > 6:
                print(f"    ... {len(rep.errors) - 6} more")
        elif not args.summary:
            print(f"ok    {rep.label!r}")
        if args.verbose:
            for w in rep.warnings:
                print("   warn", w)
    print(f"\n{n_docs} documents, {n_bad} failed, {n_warn} warnings")
    return 1 if n_bad else 0


if __name__ == "__main__":
    sys.exit(main())
