"""Fitting a candidate, comparing it with the installed model, storing and switching models.
Qt-free; the encoder is the deterministic fake and no ONNX file is read."""
import json
import os

import numpy as np
import pytest

from classify.span_engine import RulesSpanEngine
from classify.token_encoder import FakeTokenEncoder
from classify.training import dataset as ds
from classify.training import pipeline, registry
from classify.training.evaluation import (LabelMetrics, Metrics, average_precision, decide, measure)
from classify.training.fitting import FitConfig, FitError, fit_candidate, pick_threshold
from classify.training.proposals import Proposal
from classify.types import LABELS, BlockInfo

FILLER = ["alpha", "beta", "gamma", "delta", "omega", "sigma", "kappa", "theta"]


def make_decisions(notes=120, seed=1, trigger="zorblax", label="warn"):
    """Each note: two blocks with the trigger word (accepted) and two without (turned down).
    The trigger is a made-up word no rule knows, so only a learned model can find it."""
    rng = np.random.default_rng(seed)
    out = {}
    for n in range(notes):
        uid = f"note-{n}"
        for b in range(4):
            has = b < 2
            words = list(rng.choice(FILLER, 6))
            if has:
                words.insert(int(rng.integers(0, 6)), trigger)
            text = " ".join(words)
            p = Proposal(uid, BlockInfo(text=text, pos=b, n_in_note=4), "", "", 0, len(text), label,
                         0.6, None, 0.0, "teacher")
            record = ds.decision_record(p, ds.ACCEPT if has else ds.REJECT, label if has else None)
            d = ds._decision_from(record)
            out[d.id] = d
    return out


def examples_of(decisions):
    return ds.examples_from(decisions.values())


# ------------------------------------------------------------------ numbers

def test_average_precision_by_hand():
    assert average_precision(np.array([.9, .8, .7, .6]), np.array([1, 0, 1, 0])) == pytest.approx(0.5 + 0.5 * 2 / 3)
    assert average_precision(np.array([.5, .5]), np.array([1, 0])) == pytest.approx(0.5)      # ties count together
    assert average_precision(np.array([.9, .1]), np.array([1, 0])) == pytest.approx(1.0)
    assert average_precision(np.array([.9, .1]), np.array([0, 0])) is None


def test_the_threshold_is_the_lowest_one_that_stays_precise():
    scores = np.array([.95, .9, .85, .8, .4, .35, .3, .2])
    y = np.array([1, 1, 1, 1, 0, 1, 0, 0], dtype=float)
    assert pick_threshold(scores, y, FitConfig(precision_target=0.8)) == pytest.approx(0.35)
    assert pick_threshold(scores, y, FitConfig(precision_target=1.0)) == pytest.approx(0.8)
    assert pick_threshold(np.array([.9, .8, .7]), np.array([0, 0, 0.0]), FitConfig()) is None
    assert pick_threshold(np.array([.9]), np.array([1.0]), FitConfig()) is None            # one example proves nothing
    assert pick_threshold(np.array([.9, .8]), np.array([1, 1.0]), FitConfig(min_threshold=0.85)) == 0.85


# ------------------------------------------------------------------ fitting

def test_a_candidate_learns_the_trigger_and_keeps_rare_labels_with_the_rules():
    train, _ = ds.split_examples(examples_of(make_decisions()))
    cand = fit_candidate(FakeTokenEncoder(), train)
    assert cand.modes["warn"] == "both" and 0.25 <= cand.thresholds["warn"] <= 1.0
    for label in LABELS:
        if label != "warn":
            assert cand.modes[label] == "rules" and "needs" in cand.status[label]
    assert cand.positives["warn"] == cand.negatives["warn"] == len(train) // 2
    assert cand.notes == len({e.note_uid for e in train})


def test_a_label_with_no_turned_down_examples_is_used_with_a_cautious_threshold():
    ds_ = {k: v for k, v in make_decisions(40).items() if v.decision == ds.ACCEPT}
    cand = fit_candidate(FakeTokenEncoder(), examples_of(ds_))
    assert cand.modes["warn"] == "both" and cand.thresholds["warn"] == FitConfig().unchecked_threshold
    assert "no turned-down" in cand.status["warn"]


def test_nothing_to_learn_from_is_an_error():
    with pytest.raises(FitError):
        fit_candidate(FakeTokenEncoder(), [])
    empty = [ds.Example("n", BlockInfo(text="   "), {"warn"}, {"warn"})]
    with pytest.raises(FitError):
        fit_candidate(FakeTokenEncoder(), empty)


def test_cancelling_during_the_fit_is_an_error_not_a_half_model():
    train, _ = ds.split_examples(examples_of(make_decisions(30)))
    with pytest.raises(FitError, match="cancelled"):
        fit_candidate(FakeTokenEncoder(), train, cancelled=lambda: True)


def test_only_judged_labels_are_learned_from():
    d = make_decisions(60)
    for_other = {}
    for k, v in d.items():                                  # the same blocks, judged for another label only
        p = Proposal(v.note_uid, v.block, "", "", v.start, v.end, "def", 0.6, None, 0.0, "t")
        rec = ds.decision_record(p, ds.REJECT, None)
        x = ds._decision_from(rec)
        for_other[x.id] = x
    train, _ = ds.split_examples(examples_of(for_other))
    cand = fit_candidate(FakeTokenEncoder(), train)
    assert cand.positives["warn"] == 0 and cand.modes["warn"] == "rules"


# ------------------------------------------------------------------ measuring and deciding

def test_measure_counts_only_judged_pairs():
    ex = [ds.Example("a", BlockInfo(text="Careful with the payment flow"), {"warn"}, {"warn"}),
          ds.Example("b", BlockInfo(text="plain words only here"), set(), {"warn"}),
          ds.Example("c", BlockInfo(text="Careful with the payment flow"), set(), {"def"})]     # warn never judged
    m = measure(RulesSpanEngine(), ex)
    assert (m.per_label["warn"].positives, m.per_label["warn"].negatives) == (1, 1)
    assert m.per_label["warn"].ap == 1.0 and m.per_label["warn"].precision == 1.0 and m.per_label["warn"].recall == 1.0
    assert (m.per_label["def"].positives, m.per_label["def"].negatives) == (0, 1)
    assert m.per_label["def"].ap is None


def metrics(**per):
    return Metrics({l: LabelMetrics(*per.get(l, (0, 0, None))) for l in LABELS})


def test_too_little_held_out_data_never_installs():
    v = decide(metrics(warn=(3, 9, 0.9)), metrics(warn=(3, 9, 0.5)))
    assert not v.install and "Not enough reviewed examples" in v.reasons[0] and "Warning 3/9" in v.reasons[0]
    assert not decide(metrics(), metrics()).install


def test_a_clear_improvement_installs():
    v = decide(metrics(warn=(10, 10, 0.9), key=(8, 6, 0.8)), metrics(warn=(10, 10, 0.6), key=(8, 6, 0.7)))
    assert v.install and v.compared == ["key", "warn"] or v.compared == ["warn", "key"]
    assert v.macro_new > v.macro_old


def test_a_tiny_improvement_does_not_install():
    v = decide(metrics(warn=(10, 10, 0.61)), metrics(warn=(10, 10, 0.60)))
    assert not v.install and any("not better by at least" in r for r in v.reasons)


def test_one_label_getting_clearly_worse_blocks_the_install():
    v = decide(metrics(warn=(10, 10, 1.0), key=(10, 10, 0.5)), metrics(warn=(10, 10, 0.6), key=(10, 10, 0.7)))
    assert not v.install and any("Key point got worse" in r for r in v.reasons)


def test_a_label_without_enough_support_is_not_compared_but_does_not_block():
    v = decide(metrics(warn=(10, 10, 0.9), q=(2, 9, 0.1)), metrics(warn=(10, 10, 0.5), q=(2, 9, 0.9)))
    assert v.install and v.compared == ["warn"]


# ------------------------------------------------------------------ the model registry

def base_folder(tmp_path):
    base = tmp_path / "base"
    base.mkdir(parents=True, exist_ok=True)
    (base / "enc.onnx").write_bytes(b"onnx" * 100)
    (base / "tokenizer.json").write_bytes(b"{}")
    from classify.features import FEATURES_VERSION
    from classify.span_head import SPAN_FEATURES_VERSION
    (base / "manifest.json").write_text(json.dumps({
        "features_version": FEATURES_VERSION, "span_features_version": SPAN_FEATURES_VERSION,
        "encoder": {"file": "enc.onnx", "tokenizer": "tokenizer.json", "max_len": 128}}), encoding="utf-8")
    return str(base)


def a_candidate():
    train, _ = ds.split_examples(examples_of(make_decisions(30)))
    return fit_candidate(FakeTokenEncoder(), train)


@pytest.fixture(scope="module")
def candidate():
    return a_candidate()


def test_a_written_candidate_is_a_complete_valid_folder(tmp_path, candidate):
    cdir = str(tmp_path / "cls")
    folder = registry.write_candidate(cdir, "m-1", base_folder(tmp_path), candidate, {"note": "x"}, parent=None)
    assert registry.problem_with(folder) is None
    manifest = json.load(open(os.path.join(folder, "manifest.json"), encoding="utf-8"))
    assert manifest["encoder"] == {"file": "enc.onnx", "tokenizer": "tokenizer.json", "max_len": 128}
    assert manifest["modes"]["warn"] == "both" and set(manifest["files"]) == {"enc.onnx", "tokenizer.json", "span_head.npz"}
    assert not [n for n in os.listdir(os.path.join(cdir, "models")) if n.startswith(".")]
    with pytest.raises(registry.RegistryError):
        registry.write_candidate(cdir, "m-1", base_folder(tmp_path), candidate)           # never overwrite a model


def test_a_failed_build_leaves_nothing_behind(tmp_path, candidate):
    base = base_folder(tmp_path)
    os.remove(os.path.join(base, "tokenizer.json"))
    cdir = str(tmp_path / "cls")
    with pytest.raises(registry.RegistryError):
        registry.write_candidate(cdir, "m-1", base, candidate)
    assert registry.list_models(cdir) == [] and os.listdir(os.path.join(cdir, "models")) == []


def test_a_damaged_model_is_refused_and_never_becomes_active(tmp_path, candidate):
    cdir = str(tmp_path / "cls")
    folder = registry.write_candidate(cdir, "m-1", base_folder(tmp_path), candidate)
    with open(os.path.join(folder, "enc.onnx"), "ab") as handle:
        handle.write(b"x")                                          # a torn or tampered copy
    assert "wrong size" in registry.problem_with(folder)
    with pytest.raises(registry.RegistryError):
        registry.install(cdir, "m-1")
    assert registry.active_dir(cdir) is None


def test_install_switches_atomically_and_rollback_returns(tmp_path, candidate):
    cdir = str(tmp_path / "cls")
    base = base_folder(tmp_path)
    for name in ("m-1", "m-2"):
        registry.write_candidate(cdir, name, base, candidate)
    registry.install(cdir, "m-1")
    assert registry.active_dir(cdir) == registry.model_path(cdir, "m-1")
    registry.install(cdir, "m-2")
    assert registry.read_active(cdir)["previous"] == "m-1"
    registry.install(cdir, "m-2")                                    # installing the active one again keeps the real previous
    assert registry.read_active(cdir)["previous"] == "m-1"
    assert registry.rollback(cdir) == "m-1" and registry.read_active(cdir)["id"] == "m-1"
    assert registry.rollback(cdir) == "m-2"                          # and forward again
    registry.clear_active(cdir)
    assert registry.active_dir(cdir) is None and registry.read_active(cdir)["previous"] == "m-2"
    assert registry.rollback(cdir) == "m-2"


def test_rollback_without_a_previous_model_does_nothing(tmp_path):
    assert registry.rollback(str(tmp_path)) is None


def test_a_damaged_pointer_means_use_the_bundled_model(tmp_path, candidate):
    cdir = tmp_path / "cls"
    cdir.mkdir()
    (cdir / "active.json").write_text("{not json", encoding="utf-8")
    assert registry.active_dir(str(cdir)) is None
    (cdir / "active.json").write_text(json.dumps({"id": "../../etc"}), encoding="utf-8")
    assert registry.active_dir(str(cdir)) is None
    (cdir / "active.json").write_text(json.dumps({"id": "m-missing"}), encoding="utf-8")
    assert registry.active_dir(str(cdir)) is None


def test_model_ids_cannot_point_outside_the_models_folder(tmp_path):
    for bad in ("", "..", "../x", "a/b", ".hidden"):
        with pytest.raises(registry.RegistryError):
            registry.model_path(str(tmp_path), bad)


def test_which_folder_the_highlights_load(tmp_path, candidate, monkeypatch):
    cdir = str(tmp_path / "cls")
    monkeypatch.delenv("QUICKNOTES_CLASSIFIER_DIR", raising=False)
    assert registry.resolve_model_dir("bundled", cdir) == "bundled"
    registry.write_candidate(cdir, "m-1", base_folder(tmp_path), candidate)
    registry.install(cdir, "m-1")
    assert registry.resolve_model_dir("bundled", cdir) == registry.model_path(cdir, "m-1")
    assert registry.resolve_model_dir("bundled", None) == "bundled"
    monkeypatch.setenv("QUICKNOTES_CLASSIFIER_DIR", "/elsewhere")
    assert registry.resolve_model_dir("bundled", cdir) == "/elsewhere"


def test_pruning_keeps_the_active_and_previous_models(tmp_path, candidate):
    cdir = str(tmp_path / "cls")
    base = base_folder(tmp_path)
    for i in range(1, 8):
        registry.write_candidate(cdir, f"m-{i}", base, candidate)
    registry.install(cdir, "m-1")
    registry.install(cdir, "m-2")
    removed = registry.prune(cdir, keep=3)
    left = registry.list_models(cdir)
    assert {"m-1", "m-2"} <= set(left) and len(left) == 3 and len(removed) == 4
    os.makedirs(os.path.join(cdir, "models", ".building-old"))
    registry.prune(cdir, keep=3)
    assert not os.path.exists(os.path.join(cdir, "models", ".building-old"))


# ------------------------------------------------------------------ the whole round

def run(tmp_path, decisions, active=None, **kw):
    enc = FakeTokenEncoder()
    cdir = str(tmp_path / "cls")
    return pipeline.train_and_compare(
        decisions, cdir, base_folder(tmp_path), encoder_factory=lambda folder: enc,
        active_factory=active or (lambda folder: (RulesSpanEngine(), "the built-in rules")), **kw), cdir, enc


def test_a_model_that_beats_the_rules_on_unseen_notes_may_be_installed(tmp_path):
    out, cdir, _ = run(tmp_path, make_decisions())
    assert out.verdict.install, out.verdict.reasons
    assert out.new.per_label["warn"].ap > out.old.per_label["warn"].ap + 0.2
    assert out.active_name == "the built-in rules"
    assert out.train_examples + out.test_examples == 480 and out.test_examples > 0
    registry.install(cdir, out.model_id)
    assert registry.active_dir(cdir) == out.folder
    saved = json.load(open(os.path.join(out.folder, "manifest.json"), encoding="utf-8"))
    assert saved["summary"]["installable"] is True and saved["summary"]["compared_with"] == "the built-in rules"


def test_the_new_model_is_never_trained_on_the_test_notes(tmp_path, monkeypatch):
    seen = {}
    real = pipeline.fit_candidate

    def spy(encoder, examples, *a, **k):
        seen["uids"] = {e.note_uid for e in examples}
        return real(encoder, examples, *a, **k)

    monkeypatch.setattr(pipeline, "fit_candidate", spy)
    out, _, _ = run(tmp_path, make_decisions(60))
    assert seen["uids"] and not any(ds.is_holdout(u) for u in seen["uids"])
    assert out.test_examples > 0


def test_a_model_that_is_no_better_than_the_one_installed_is_kept_but_not_offered(tmp_path):
    first, _, enc = run(tmp_path, make_decisions())
    again, cdir, _ = run(tmp_path / "second", make_decisions(),
                         active=lambda folder: (pipeline.candidate_engine(enc, first.candidate), "the installed model"))
    assert not again.verdict.install and "not better by at least" in " ".join(again.verdict.reasons)
    assert registry.problem_with(again.folder) is None and registry.active_dir(cdir) is None


def test_too_few_reviewed_notes_trains_but_cannot_be_installed(tmp_path):
    out, _, _ = run(tmp_path, make_decisions(8))
    assert not out.verdict.install and "Not enough reviewed examples" in out.verdict.reasons[0]


def test_without_an_encoder_to_build_on_it_says_so(tmp_path):
    with pytest.raises(FitError, match="updater.*make_starter_model"):
        pipeline.train_and_compare(make_decisions(5), str(tmp_path / "cls"), str(tmp_path / "nothing"),
                                   encoder_factory=lambda f: FakeTokenEncoder())


def test_progress_is_reported_in_order(tmp_path):
    steps = []
    run(tmp_path, make_decisions(30), progress=steps.append)
    assert steps[0] == "Loading the encoder" and steps[-1] == "Saving the new model"
    assert "Comparing on notes the new model has not seen" in steps


def test_the_mask_marks_exactly_the_labels_the_user_judged():
    from classify.training.fitting import encode_examples
    a = ds.Example("n1", BlockInfo(text="alpha zorblax beta"), {"warn"}, {"warn", "key"})   # key judged, turned down
    b = ds.Example("n2", BlockInfo(text="gamma delta omega"), set(), {"def"})                 # only def judged
    X, Y, M = encode_examples(FakeTokenEncoder(), [a, b], True)
    w, k, d = (LABELS.index(x) for x in ("warn", "key", "def"))
    assert M[0].tolist() == [i in (w, k) for i in range(len(LABELS))]
    assert M[1].tolist() == [i == d for i in range(len(LABELS))]
    assert (Y[0, w], Y[0, k], Y[1, d]) == (1.0, 0.0, 0.0) and Y[1, w] == 0.0
