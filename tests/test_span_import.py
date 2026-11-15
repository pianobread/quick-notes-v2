"""The LLM span-label importer: quotes are located verbatim, anything doubtful is dropped."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dev_tools", "classifier"))

from import_span_labels import convert, locate, to_markup  # noqa: E402

from classify.span_markup import parse_block  # noqa: E402


def row(text, *spans):
    return json.dumps({"text": text, "spans": [{"quote": q, "label": l} for q, l in spans]})


def test_quotes_become_markup_that_the_span_parser_reads_back():
    text = "Photosynthesis is how plants make sugar, but don't confuse it with respiration."
    out = convert([row(text, ("Photosynthesis is how plants make sugar", "def"),
                       ("don't confuse it with respiration", "warn"))])
    info, spans = parse_block(out[0])
    assert info.text == text
    assert [(info.text[s.start:s.end], s.label) for s in spans] == [
        ("Photosynthesis is how plants make sugar", "def"), ("don't confuse it with respiration", "warn")]


def test_whitespace_is_folded_and_a_repeated_quote_takes_the_next_occurrence():
    text = "do it   now and do it later"
    assert locate(text, "do it now", []) == (0, 11)
    first = locate(text, "do it", [])
    assert locate(text, "do it", [first]) == (16, 21)


def test_bad_quotes_labels_and_crossing_spans_are_dropped_with_a_message():
    warnings = []
    text = "alpha beta gamma delta"
    out = convert([row(text, ("not in the text", "key"), ("alpha beta", "nope"),
                       ("alpha beta gamma", "def"), ("gamma delta", "warn"), ("beta", "key")),
                   "not json"], warn=warnings.append)
    assert len(out) == 1 and len(warnings) == 4
    assert out[0] == "{def|alpha {key|beta} gamma} delta"


def test_equal_ranges_become_one_multi_label_span():
    assert to_markup("pick it up", [(0, 10, "act"), (0, 10, "warn")]) == "{act,warn|pick it up}"
