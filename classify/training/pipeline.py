"""Train a candidate from the review file, compare it with what is installed, keep it.

Runs on a worker thread (numpy and files only). Nothing here installs a model: the caller
shows the verdict and installs with ``registry.install`` when the user agrees and the verdict
allows it."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from classify.span_engine import RulesSpanEngine, SpanEngine, SpanEngineConfig
from classify.training import registry
from classify.training.dataset import Decision, Example, examples_from, split_examples
from classify.training.evaluation import Metrics, Verdict, decide, measure
from classify.training.fitting import Candidate, FitConfig, FitError, fit_candidate
from classify.types import LABELS

logger = logging.getLogger(__name__)


@dataclass
class Outcome:
    model_id: str
    folder: str
    candidate: Candidate
    new: Metrics
    old: Metrics
    verdict: Verdict
    active_name: str            # what the new one was compared with
    train_examples: int
    test_examples: int


def choose_base_dir(classifier_dir: str, bundled: str) -> Optional[str]:
    """The model whose encoder the new head is built on: the installed one, else the bundled one."""
    for folder in (registry.active_dir(classifier_dir), bundled):
        if folder and os.path.isfile(os.path.join(folder, registry.MANIFEST_FILE)):
            return folder
    return None


def default_encoder(folder: str):
    try:
        from classify.token_encoder import load_onnx_encoder
        return load_onnx_encoder(folder, threads=2)
    except ImportError as exc:
        raise FitError(f"the encoder needs a package this build does not include ({exc.name})") from exc


def default_active_engine(folder: Optional[str]):
    """The model being replaced as the app runs it, or the rules when there is none."""
    if folder:
        from classify.model_folder import load_span_engine
        engine, reason = load_span_engine(folder)
        if engine is not None:
            return engine, "the installed model"
        logger.info("Installed model not usable for the comparison (%s); comparing with the rules", reason)
    return RulesSpanEngine(), "the built-in rules"


def candidate_engine(encoder, candidate: Candidate) -> SpanEngine:
    config = SpanEngineConfig(use_context=candidate.use_context)
    config.thresholds.update(candidate.thresholds)
    config.modes.update(candidate.modes)
    return SpanEngine(encoder, candidate.head, config)


def train_and_compare(decisions: Dict[str, Decision], classifier_dir: str, bundled: str,
                      progress: Callable[[str], None] = lambda message: None,
                      cancelled: Callable[[], bool] = lambda: False,
                      encoder_factory: Callable[[str], object] = default_encoder,
                      active_factory: Callable[[Optional[str]], tuple] = default_active_engine,
                      config: Optional[FitConfig] = None) -> Outcome:
    base = choose_base_dir(classifier_dir, bundled)
    if base is None:
        raise FitError("there is no highlight model to build on yet. Open the Quick Notes updater and tick "
                       "Highlight training: it installs a starting model with the libraries. Running from source: "
                       "python dev_tools/classifier/make_starter_model.py once (it downloads a small encoder and "
                       "installs a starting model), or put an exported model folder in resources/models/note-classifier")
    examples = examples_from(decisions.values())
    train, test = split_examples(examples)
    if not train:
        raise FitError("every reviewed note is a held-out test note; review snippets from more notes")
    progress("Loading the encoder")
    encoder = encoder_factory(base)
    candidate = fit_candidate(encoder, train, config, progress, cancelled)
    if cancelled():
        raise FitError("cancelled")

    progress("Comparing on notes the new model has not seen")
    new_engine = candidate_engine(encoder, candidate)
    old_engine, active_name = active_factory(registry.active_dir(classifier_dir) or
                                             (bundled if os.path.isfile(os.path.join(bundled, registry.MANIFEST_FILE)) else None))
    new_metrics, old_metrics = measure(new_engine, test), measure(old_engine, test)
    verdict = decide(new_metrics, old_metrics)

    progress("Saving the new model")
    parent = (registry.read_active(classifier_dir) or {}).get("id")
    model_id = registry.new_model_id()
    summary = {
        "compared_with": active_name, "installable": verdict.install, "reasons": verdict.reasons,
        "average_precision": {l: {"new": new_metrics.per_label[l].ap, "old": old_metrics.per_label[l].ap,
                                  "accepted": new_metrics.per_label[l].positives,
                                  "turned_down": new_metrics.per_label[l].negatives} for l in LABELS},
    }
    folder = registry.write_candidate(classifier_dir, model_id, base, candidate, summary, parent)
    registry.prune(classifier_dir)
    return Outcome(model_id, folder, candidate, new_metrics, old_metrics, verdict, active_name,
                   len(train), len(test))
