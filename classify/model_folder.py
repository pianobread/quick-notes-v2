"""Loads the span model from a folder, or says why it cannot (never raises to the caller).

    manifest.json   format, features_version, span_features_version, encoder{file, tokenizer, max_len},
                    labels, thresholds{label: float}, modes{label: rules|model|both|off}, use_context
    <encoder file>  int8 ONNX encoder with a last_hidden_state output
    tokenizer.json  (or vocab.txt for a bare BERT vocabulary)
    span_head.npz   word head (numpy arrays only, loaded with allow_pickle=False)
"""
from __future__ import annotations

import json
import logging
import os
from typing import Optional, Tuple

from classify.features import FEATURES_VERSION

logger = logging.getLogger(__name__)

ENV_DIR = "QUICKNOTES_CLASSIFIER_DIR"
DEFAULT_SUBDIR = os.path.join("resources", "models", "note-classifier")


def default_dir(app_root: str) -> str:
    return os.environ.get(ENV_DIR) or os.path.join(app_root, DEFAULT_SUBDIR)


def load_span_engine(folder: str) -> Tuple[Optional[object], str]:
    """(engine, "") on success, (None, reason) otherwise. Refuses a head built with other
    feature versions: serving it would silently produce wrong labels."""
    manifest_path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(manifest_path):
        return None, "no model folder"
    try:
        from classify.span_head import SPAN_FEATURES_VERSION     # numpy: only when a model is loaded

        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        if int(manifest.get("features_version", -1)) != FEATURES_VERSION:
            return None, "model was built for other block features"
        if int(manifest.get("span_features_version", -1)) != SPAN_FEATURES_VERSION:
            return None, "model was built for other span features"
        from classify.span_engine import SpanEngine, SpanEngineConfig
        from classify.span_head import LinearHead
        from classify.token_encoder import load_onnx_encoder

        head = LinearHead.load(os.path.join(folder, "span_head.npz"))
        encoder = load_onnx_encoder(folder, manifest, threads=1)
        config = SpanEngineConfig(use_context=bool(manifest.get("use_context", True)))
        config.thresholds.update({k: float(v) for k, v in manifest.get("thresholds", {}).items()})
        config.modes.update({k: v for k, v in manifest.get("modes", {}).items()})
        return SpanEngine(encoder, head, config), ""
    except Exception as exc:  # noqa: BLE001 - a bad model folder must not stop the app
        logger.warning("Note classifier model not loaded: %s", exc)
        return None, f"could not load: {exc}"
