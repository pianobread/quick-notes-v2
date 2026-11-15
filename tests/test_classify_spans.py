"""Within-block labelling: the offset-preserving cleaner, the span markup, the clause
segmenter, span decoding and scoring, rule spans, the heads, the engines and the model folder.
Qt-free (the overlay side is in test_classifier_overlay.py)."""
import json
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dev_tools", "classifier"))

from classify.model_folder import load_span_engine  # noqa: E402
from classify.segment import segment, sentence_ranges  # noqa: E402
from classify.span_engine import (CachedSpanClassifier, RulesSpanEngine, SpanEngine,  # noqa: E402
                                  SpanEngineConfig)
from classify.span_head import LinearHead, segment_features, word_features  # noqa: E402
from classify.span_markup import SpanMarkupError, parse_block, parse_span_notes  # noqa: E402
from classify.span_rules import rule_spans  # noqa: E402
from classify.spans import (DecodeConfig, SpanScores, decode_label, merge_spans,  # noqa: E402
                            resolve_overlaps, word_ranges)
from classify.text import clean_range_to_raw, clean_text, clean_text_mapped  # noqa: E402
from classify.token_encoder import FakeTokenEncoder, words_from_tokens  # noqa: E402
from classify.types import LABELS, BlockInfo, Span  # noqa: E402
from span_train import fit_logistic, fit_mil  # noqa: E402


def segs(text):
    return [text[s.start:s.end] for s in segment(text)]


# ------------------------------------------------------------------ cleaner with offsets

@pytest.mark.parametrize("raw", [
    "  plain   text ", "before ￼ after", "☐ buy milk", "￼", "a b\tc", "",
    "x ￼  ￼ y",
])
def test_mapped_cleaner_agrees_with_clean_text_and_points_at_the_right_characters(raw):
    text, offsets = clean_text_mapped(raw)
    assert text == clean_text(raw)
    assert len(offsets) == len(text)
    for ch, o in zip(text, offsets):
        assert ch == " " and raw[o].isspace() or raw[o] in "￼☐" and ch == " " or raw[o] == ch


def test_a_cleaned_range_maps_back_to_the_raw_characters():
    raw = "☐ call ￼ the   landlord today"
    text, offsets = clean_text_mapped(raw)
    start = text.index("the landlord")
    a, b = clean_range_to_raw(offsets, start, start + len("the landlord"))
    assert raw[a:b] == "the   landlord"


# ------------------------------------------------------------------ span markup

def test_markup_gives_spans_in_cleaned_coordinates_and_bold_ranges():
    info, spans = parse_block("{def|**Foo** is a thing}, but {warn|don't  touch it}.")
    assert info.text == "Foo is a thing, but don't touch it."
    assert [(info.text[s.start:s.end], s.label) for s in spans] == [
        ("Foo is a thing", "def"), ("don't touch it", "warn")]
    assert info.bold_ranges == ((0, 3),) and info.bold_any


def test_markup_prefixes_and_multi_label_spans():
    info, spans = parse_block("- [ ] {act,warn|Do not forget the keys}")
    assert info.checkbox and info.list_item
    assert sorted(s.label for s in spans) == ["act", "warn"]
    head, _ = parse_block("# {key|Big idea}")
    assert head.heading == 1 and head.bold_fraction == 1.0


@pytest.mark.parametrize("line", ["{nope|x}", "{def|unclosed"])
def test_markup_rejects_unknown_labels_and_unclosed_spans(line):
    with pytest.raises(SpanMarkupError):
        parse_block(line)


def test_notes_are_grouped_and_positioned():
    notes = parse_span_notes(["// c", "=== a", "{q|One?}", "two", "=== b", "three"])
    assert [n.name for n in notes] == ["a", "b"]
    assert [b.pos for b, _ in notes[0].blocks] == [0, 1] and notes[0].blocks[0][0].n_in_note == 2
    with pytest.raises(SpanMarkupError):
        parse_span_notes(["block before any note"])


# ------------------------------------------------------------------ segmenter

def test_sentences_ignore_abbreviations_decimals_and_initials():
    text = "See Fig. 3 for details. Pi is 3.14 roughly. J. Smith agrees, e.g. here."
    assert [text[a:b] for a, b in sentence_ranges(text)] == [
        "See Fig. 3 for details. ", "Pi is 3.14 roughly. ", "J. Smith agrees, e.g. here."]


def test_clause_cues_split_and_record_the_joiner():
    s = segment("Photosynthesis is a process, but don't confuse it with respiration.")
    assert [x.joiner for x in s] == ["", "but"] and s[1].kind == "contrast"
    assert s[1].content_start == s[1].start + len("but ")          # a highlight skips the linking word
    cue = segment("It works well, never touch it")[1]
    assert cue.kind == "cue" and cue.content_start == cue.start     # "never" is part of the caution
    s = segment("Chlorophyll absorbs red light, which is why leaves look green")
    assert s[1].kind == "continue" and s[1].joiner == "which"
    s = segment("Never forget the wrapper, otherwise the name is lost")
    assert s[1].kind == "continue"


def test_things_that_must_not_split():
    assert len(segs("Buy eggs, rice, and olive oil")) == 1
    assert len(segs("Take f(x) = x^3 - 3x: the derivative is 3x^2 - 3")) == 1      # minus is not a dash
    assert segs("Watch out: a zero derivative does not guarantee an extremum") == [
        "Watch out: a zero derivative does not guarantee an extremum"]


def test_question_clause_and_parenthesis_are_their_own_segments():
    assert segs("Not sure it changed, do we still need legal sign-off?") == [
        "Not sure it changed", "do we still need legal sign-off?"]
    parts = segs("Stomata are small pores (for example they close at midday) on leaves")
    assert "for example they close at midday" in parts


def test_segments_are_ordered_non_overlapping_and_inside_the_text():
    text = "A is b; c is d - e is f. G? h, but i j k"
    last = 0
    for s in segment(text):
        assert last <= s.start < s.end <= len(text)
        last = s.end


# ------------------------------------------------------------------ decoding and snapping

def _probs(text, hot):
    return [0.9 if i in hot else 0.05 for i, _ in enumerate(word_ranges(text))]


def test_hysteresis_grows_into_neighbours_and_bridges_one_word():
    text = "aa bb cc dd ee ff gg hh"
    p = [0.05, 0.9, 0.4, 0.05, 0.9, 0.05, 0.05, 0.05]
    cfg = DecodeConfig(high=0.5, low=0.35, min_words=2, snap=False)
    spans = decode_label(text, p, "key", [], cfg)
    assert [text[s.start:s.end] for s in spans] == ["bb cc dd ee"]


def test_short_runs_are_dropped_unless_min_words_is_one():
    text = "aa bb cc dd"
    p = [0.05, 0.9, 0.05, 0.05]
    assert decode_label(text, p, "key", [], DecodeConfig(snap=False)) == []
    assert len(decode_label(text, p, "key", [], DecodeConfig(snap=False, min_words=1))) == 1


def test_snap_extends_to_the_clause_and_grow_mode_needs_one_word():
    text = "Foo is a thing, but never touch it now"
    p = _probs(text, {5})                                  # only "never" fires
    s = segment(text)
    grown = decode_label(text, p, "warn", s, DecodeConfig(min_words=1, snap_cover=0.01))
    assert [text[x.start:x.end] for x in grown] == ["never touch it now"]
    assert decode_label(text, p, "warn", s, DecodeConfig()) == []


def test_spans_do_not_end_on_punctuation_and_merge_across_it():
    text = "do this, and then this."
    p = [0.9] * 5
    spans = decode_label(text, p, "act", [], DecodeConfig(snap=False))
    assert text[spans[0].start:spans[0].end] == "do this, and then this"
    merged = merge_spans("ab, cd", [Span(0, 2, "key"), Span(4, 6, "key")])
    assert len(merged) == 1 and (merged[0].start, merged[0].end) == (0, 6)
    assert len(merge_spans("ab xx cd", [Span(0, 2, "key"), Span(6, 8, "key")])) == 2     # a word between
    assert len(merge_spans("ab, but cd", [Span(0, 2, "key"), Span(8, 10, "key")])) == 1    # only a linking word


def test_overlaps_are_resolved_by_paint_priority():
    pieces = resolve_overlaps([Span(0, 10, "key"), Span(4, 8, "warn")])
    assert [(p.start, p.end, p.label) for p in pieces] == [(0, 4, "key"), (4, 8, "warn"), (8, 10, "key")]
    assert resolve_overlaps([]) == []


# ------------------------------------------------------------------ scoring

def test_scores_count_words_spans_and_blocks():
    text = "aa bb cc dd ee"
    gold = [Span(0, 8, "def"), Span(9, 14, "q")]
    pred = [Span(0, 5, "def"), Span(9, 14, "key")]
    sc = SpanScores()
    sc.add_block(text, gold, pred)
    assert (sc.words["def"].tp, sc.words["def"].fn, sc.words["def"].fp) == (2, 1, 0)
    assert sc.words["q"].fn == 2 and sc.words["key"].fp == 2
    assert sc.spans["def"].tp == 1                                # IoU 5/8 >= 0.5
    assert sc.spans["q"].fn == 1 and sc.spans["key"].fp == 1
    assert sc.any_words.fp == 0 and sc.any_words.tp == 4          # "any highlight" ignores the label
    assert 0.0 < sc.summary()["word_macro_f1"] < 1.0


# ------------------------------------------------------------------ rule spans

def _info(text, **kw):
    return BlockInfo(text=text, **kw)


def test_rules_label_each_clause_separately():
    info, _ = parse_block("Photosynthesis is the process plants use to make sugar, but don't confuse it with respiration.")
    got = {(info.text[s.start:s.end], s.label) for s in rule_spans(info)}
    assert ("Photosynthesis is the process plants use to make sugar", "def") in got
    assert ("don't confuse it with respiration", "warn") in got
    assert len(got) == 2


def test_a_continuation_clause_inherits_but_a_task_does_not():
    info, _ = parse_block("Never forget functools.wraps, otherwise the name is lost.")
    spans = rule_spans(info)
    assert [(s.label, s.start, s.end) for s in spans] == [("warn", 0, len(info.text.rstrip(".")))]   # the otherwise-clause is covered too
    task = _info("Call the landlord today, because the tap leaks")
    assert [s.label for s in rule_spans(task) if s.label == "act"] != [] and \
        all(s.end <= len("Call the landlord today") for s in rule_spans(task) if s.label == "act")


def test_bold_phrase_becomes_a_key_span_but_a_heading_does_not():
    info, _ = parse_block("We talked for a long time about many other things and **the budget froze** apparently")
    keys = [info.text[s.start:s.end] for s in rule_spans(info) if s.label == "key"]
    assert keys == ["the budget froze"]
    head, _ = parse_block("# **Big plan**")
    assert rule_spans(head) == []


def test_rule_spans_agree_with_the_gold_on_clear_cases():
    notes = parse_span_notes([
        "=== t", "{q|Is that claim testable?}", "{act|Email the TA about the extension}",
        "{ex|For example a cloze card hides one word}", "Finished two chapters on the train."])
    for info, gold in notes[0].blocks:
        got = {(s.start, s.end, s.label) for s in rule_spans(info)}
        assert got == {(s.start, s.end, s.label) for s in gold}, info.text


# ------------------------------------------------------------------ encoder, heads

def test_fake_encoder_returns_one_state_per_word_and_a_unit_pooled_vector():
    enc = FakeTokenEncoder().encode(["one two  three", ""])
    assert enc[0].word_states.shape == (3, 32) and enc[0].word_valid.all()
    assert abs(np.linalg.norm(enc[0].pooled) - 1.0) < 1e-5
    assert enc[1].word_states.shape == (0, 32)


def test_word_pieces_are_averaged_per_word_and_special_tokens_ignored():
    text = "ab cdef"
    states = np.arange(8, dtype=np.float32).reshape(4, 2)     # [CLS] ab cd ##ef  (SEP omitted)
    offsets = [(0, 0), (0, 2), (3, 5), (5, 7)]
    enc = words_from_tokens(text, offsets, [1, 0, 0, 0], states, states)
    assert enc.word_states[0].tolist() == [2.0, 3.0]
    assert enc.word_states[1].tolist() == [5.0, 6.0]          # mean of the two pieces
    gap = words_from_tokens("ab cd", [(0, 0), (0, 2)], [1, 0], states[:2], states[:2])
    assert gap.word_valid.tolist() == [True, False]           # no token: flagged, zero state


def _toy(n=60, seed=0):
    """Blocks where the word 'never' decides 'warn' (the rest is filler)."""
    rng = np.random.default_rng(seed)
    filler = ["alpha", "beta", "gamma", "delta", "sigma", "omega", "theta", "kappa"]
    blocks, y = [], []
    for i in range(n):
        words = list(rng.choice(filler, 6))
        warn = i % 2 == 0
        if warn:
            words.insert(int(rng.integers(0, 6)), "never")
        blocks.append(BlockInfo(text=" ".join(words)))
        y.append([1.0 if (l == "warn" and warn) else 0.0 for l in LABELS])
    return blocks, np.array(y, dtype=np.float32)


def test_mil_head_learns_the_trigger_word_from_block_labels_only():
    blocks, y = _toy()
    enc = FakeTokenEncoder()
    encoded = enc.encode([b.text for b in blocks])
    X = [word_features(b, e, segment(b.text), True) for b, e in zip(blocks, encoded)]
    head = fit_mil(X, y)
    col = head.labels.index("warn")
    hits = 0
    for b, e, x in zip(blocks, encoded, X):
        p = head.proba(x)[:, col]
        top = word_ranges(b.text)[int(p.argmax())]
        hits += (b.text[top[0]:top[1]] == "never") == ("never" in b.text.split())
    assert hits >= len(blocks) * 0.9
    assert head.proba(X[0]).shape == (len(word_ranges(blocks[0].text)), len(LABELS))


def test_head_roundtrips_without_pickle(tmp_path):
    blocks, y = _toy(20)
    enc = FakeTokenEncoder().encode([b.text for b in blocks])
    X = np.concatenate([word_features(b, e, segment(b.text), True) for b, e in zip(blocks, enc)])
    Y = np.concatenate([np.repeat(y[i:i + 1], len(e.words), axis=0) for i, e in enumerate(enc)])
    head = fit_logistic(X, Y)
    head.save(str(tmp_path / "h.npz"))
    again = LinearHead.load(str(tmp_path / "h.npz"))
    assert np.allclose(head.proba(X), again.proba(X))
    assert head.coef[head.labels.index("def")].any() == False          # a label without positives never fires


def test_a_head_file_holding_pickled_objects_is_refused(tmp_path):
    np.savez(str(tmp_path / "bad.npz"), labels=np.array(["def"]), mean=np.zeros(2), scale=np.ones(2),
             coef=np.array([object()], dtype=object), intercept=np.zeros(1))
    with pytest.raises(ValueError):
        LinearHead.load(str(tmp_path / "bad.npz"))


def test_feature_builders_have_consistent_widths():
    info, _ = parse_block("Foo is a thing, but never touch it.")
    enc = FakeTokenEncoder().encode([info.text])[0]
    s = segment(info.text)
    for ctx in (True, False):
        assert word_features(info, enc, s, ctx).shape[0] == len(enc.words)
        assert segment_features(info, enc, s, ctx).shape[0] == len(s)
    assert word_features(info, enc, s, True).shape[1] == word_features(info, enc, s, False).shape[1] + 32


# ------------------------------------------------------------------ engines

def _trained_engine(**cfg):
    blocks, y = _toy()
    enc = FakeTokenEncoder()
    encoded = enc.encode([b.text for b in blocks])
    X = [word_features(b, e, segment(b.text), True) for b, e in zip(blocks, encoded)]
    config = SpanEngineConfig(**cfg)
    return SpanEngine(enc, fit_mil(X, y), config)


def test_span_engine_unites_model_and_rule_spans():
    engine = _trained_engine()
    block = BlockInfo(text="alpha beta gamma never delta, but Call the landlord about the tap")
    result = engine.classify([block])[0]
    labels = {s.label for s in result.spans}
    assert "warn" in labels                       # from the head (no rule cue besides "never")
    assert result.source == "model" and result.scores["warn"] > 0.3


def test_modes_choose_rules_model_both_or_off():
    block = BlockInfo(text="alpha beta never gamma delta, but email the maintainer tomorrow")
    only_rules = _trained_engine(modes={l: "rules" for l in LABELS}).classify([block])[0]
    assert {s.label for s in only_rules.spans} == {s.label for s in rule_spans(block)}
    off = _trained_engine(modes={l: "off" for l in LABELS}).classify([block])[0]
    assert off.spans == ()


def test_encoder_budget_leaves_rule_spans_now_and_the_rest_pending():
    engine = _trained_engine(budget=2)
    blocks = [BlockInfo(text=f"alpha {w} never beta gamma delta") for w in "abcdef"]
    first = engine.classify(blocks)
    assert engine.pending == 4 and sum(r.source == "model" for r in first) == 2
    for _ in range(3):
        engine.classify(blocks)
    assert engine.pending == 0 and all(r.source == "model" for r in engine.classify(blocks))


def test_results_waiting_for_the_model_are_not_cached():
    engine = _trained_engine(budget=1)
    cached = CachedSpanClassifier(engine)
    blocks = [BlockInfo(text="alpha never beta gamma"), BlockInfo(text="delta never sigma omega")]
    cached.classify(blocks)
    assert cached.pending == 1 and len(cached.cache) == 1
    cached.classify(blocks)
    assert cached.pending == 0 and len(cached.cache) == 2


def test_an_encoder_failure_drops_to_the_rules_instead_of_raising():
    engine = _trained_engine()

    class Boom:
        dim = 32

        def encode(self, texts):
            raise RuntimeError("session died")

    engine.encoder = Boom()
    block = BlockInfo(text="Never leave the stove unattended")
    result = engine.classify([block])[0]
    assert engine.degraded and result.source == "rules"
    assert {s.label for s in result.spans} == {"warn"}


def test_non_latin_and_empty_blocks_are_skipped():
    engine = RulesSpanEngine()
    assert engine.classify([BlockInfo(text="これは日本語です"), BlockInfo(text="")])[0].spans == ()


def test_bold_changes_the_cache_key():
    cached = CachedSpanClassifier(RulesSpanEngine())
    plain = BlockInfo(text="we ship the beta on the 20th", bold_any=True, bold_fraction=0.5)
    bold = BlockInfo(text="we ship the beta on the 20th", bold_any=True, bold_fraction=0.5,
                     bold_ranges=((0, 11),))
    a = cached.classify([plain])[0]
    b = cached.classify([bold])[0]                     # same text and bold share: must not reuse a's result
    assert a.spans != b.spans and any(sp.label == "key" for sp in b.spans)


# ------------------------------------------------------------------ model folder

def test_missing_or_mismatched_model_folders_are_refused_with_a_reason(tmp_path):
    engine, reason = load_span_engine(str(tmp_path))
    assert engine is None and reason == "no model folder"
    (tmp_path / "manifest.json").write_text(json.dumps({"features_version": 99}), encoding="utf-8")
    engine, reason = load_span_engine(str(tmp_path))
    assert engine is None and "block features" in reason
    (tmp_path / "manifest.json").write_text(
        json.dumps({"features_version": 2, "span_features_version": 7}), encoding="utf-8")
    assert "span features" in load_span_engine(str(tmp_path))[1]
    (tmp_path / "manifest.json").write_text(
        json.dumps({"features_version": 2, "span_features_version": 1, "encoder": {"file": "x.onnx"}}),
        encoding="utf-8")
    engine, reason = load_span_engine(str(tmp_path))
    assert engine is None and reason.startswith("could not load")
