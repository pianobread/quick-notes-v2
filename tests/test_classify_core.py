"""Qt-free tests for the note classifier core (``classify/``)."""
from classify.cache import BoundedCache, block_key
from classify.engine import CachedClassifier, RulesEngine
from classify.encoder import FakeEncoder
from classify.features import FEATURE_NAMES, FEATURES_VERSION, format_features
from classify.markup import from_markup
from classify.rules import rule_labels
from classify.text import clean_text, is_mostly_latin
from classify.types import LABELS, BlockInfo


def labels_of(line: str) -> set:
    return set(rule_labels(from_markup([line])[0]))


# ---------------------------------------------------------------- text

def test_clean_text_removes_objects_checkboxes_and_collapses_space():
    assert clean_text("☐  buy ￼  milk\t") == "buy milk"
    assert clean_text("￼") == ""


def test_non_latin_text_is_not_classified():
    assert is_mostly_latin("What is entropy?")
    assert not is_mostly_latin("ما هو الملف")
    assert not is_mostly_latin("12 + 3 = 15")
    assert RulesEngine().classify([BlockInfo(text="ما هو الملف?")])[0].labels == frozenset()


# ---------------------------------------------------------------- markup builder

def test_markup_builds_formatting_facts():
    blocks = from_markup(["# Title", "- [ ] call bob", "- a bullet", "plain **bold** text", "", "last"])
    assert [b.heading for b in blocks] == [1, 0, 0, 0, 0]
    assert blocks[1].checkbox and blocks[1].list_item and blocks[1].text == "call bob"
    assert blocks[2].list_item and not blocks[2].checkbox
    assert blocks[3].bold_any and 0 < blocks[3].bold_fraction < 1
    assert blocks[0].bold_fraction == 1.0            # a heading is bold in the editor
    assert [b.pos for b in blocks] == [0, 1, 2, 3, 4]  # blank lines do not count
    assert all(b.n_in_note == 5 for b in blocks)


# ---------------------------------------------------------------- features

def test_features_have_stable_shape_and_ranges():
    assert FEATURES_VERSION == 2 and len(FEATURE_NAMES) == 12
    for block in from_markup(["# H", "- [ ] x?", "A longer line: " + "word " * 80, "42 7"]):
        feats = format_features(block)
        assert len(feats) == len(FEATURE_NAMES)
        assert all(0.0 <= f <= 1.0 for f in feats)


def test_features_specific_values():
    q = from_markup(["is it?", "tail:"])
    f0, f1 = format_features(q[0]), format_features(q[1])
    names = {n: i for i, n in enumerate(FEATURE_NAMES)}
    assert f0[names["ends_question"]] == 1.0 and f0[names["is_first"]] == 1.0
    assert f1[names["ends_colon"]] == 1.0 and f1[names["is_last"]] == 1.0 and f1[names["rel_pos"]] == 1.0


# ---------------------------------------------------------------- rules

def test_each_label_has_a_positive_rule():
    assert "def" in labels_of("A monad is a type constructor with two operations.")
    assert "def" in labels_of("TCP stands for Transmission Control Protocol.")
    assert "key" in labels_of("Key point: the cache is per block.")
    assert "act" in labels_of("- [ ] pay rent")
    assert "act" in labels_of("TODO: email the landlord")
    assert "q" in labels_of("Why does the cache evict old entries?")
    assert "ex" in labels_of("For example, Maybe wraps an optional value.")
    assert "warn" in labels_of("Warning: never share your API keys.")


def test_rules_stay_quiet_on_plain_prose():
    assert labels_of("The meeting went fine and we talked about lunch.") == set()
    assert labels_of("Notes from Tuesday") == set()


def test_question_is_not_also_a_definition():
    assert labels_of("What is a monad?") == {"q"}


def test_bare_verb_rule_needs_a_short_block_or_list_item():
    assert "act" not in labels_of("Review of the long history of the project and why it all happened this way in the end.")
    assert "act" in labels_of("- Review the draft")


def test_fully_bold_short_block_is_a_key_point_but_a_heading_is_not():
    assert "key" in labels_of("**Cache keys follow block content**")
    assert labels_of("# **Cache keys follow block content**") == set()


# ---------------------------------------------------------------- cache and engine

def test_bounded_cache_evicts_by_bytes_and_keeps_newest():
    cache = BoundedCache(max_bytes=100)
    for i in range(10):
        cache.put(i, f"v{i}", 30)
    assert cache.size_bytes <= 100
    assert cache.get(9) == "v9" and cache.get(0) is None
    cache.put("huge", "x", 1000)           # larger than the whole budget: not stored
    assert cache.get("huge") is None and cache.size_bytes <= 100


def test_cache_key_ignores_position_only_when_engine_does():
    a = from_markup(["one", "two", "three"])
    b = from_markup(["inserted", "one", "two", "three"])[1:]
    assert a[1].text == b[1].text
    assert block_key(a[1], use_position=False) == block_key(b[1], use_position=False)
    assert block_key(a[1], use_position=True) != block_key(b[1], use_position=True)


def test_cached_classifier_results_survive_an_insert_and_hit_the_cache():
    calls = []

    class Counting(RulesEngine):
        def classify(self, blocks):
            calls.append(len(blocks))
            return super().classify(blocks)

    clf = CachedClassifier(Counting())
    note = ["A monad is a type.", "- [ ] pay rent", "Why is this?"]
    first = clf.classify(from_markup(note))
    again = clf.classify(from_markup(["new first line"] + note))
    assert calls == [3, 1]                         # only the inserted block was computed
    assert again[1:] == first


def test_fake_encoder_is_deterministic_and_normalised():
    enc = FakeEncoder(32)
    a = enc.encode(["hello world", "hello world", "completely different"])
    assert (a[0] == a[1]).all()
    assert abs(float((a[0] ** 2).sum()) - 1.0) < 1e-5
    assert enc.encode([""]).sum() == 0


def test_labels_constant_matches_rule_hit_keys():
    from classify.rules import rule_hits
    assert tuple(rule_hits(from_markup(["x y"])[0])) == LABELS


# ---------------------------------------------------------------- rules widened from the benchmark kit

def test_imperative_verbs_and_assigned_tasks_are_actions():
    assert "act" in labels_of("Read the Fed paper on anchoring expectations.")
    assert "act" in labels_of("Practice twenty flashcards before bed.")
    assert "act" in labels_of("Omar to send the revised timeline to the design team by Wednesday.")
    assert "act" not in labels_of("Reading was the main source of income for the guild in those years of growth.")


def test_example_wording_beats_definition():
    assert labels_of("Answering routine email is a typical example of shallow work.") == {"ex"}
    assert "def" in labels_of("The Estates-General was the assembly of the three social orders of France.")


def test_key_words_and_bold_anywhere_are_key_points():
    assert "key" in labels_of("The central objection is that it can justify sacrificing individuals.")
    assert "key" in labels_of("**Decision:** we ship the beta on the 20th.")
    assert "key" not in labels_of("# **Heading with bold**")
