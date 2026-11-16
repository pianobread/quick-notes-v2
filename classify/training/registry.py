"""Where trained models live and which one is active.

    <classifier dir>/models/<id>/   one complete model folder per candidate (manifest.json,
                                    span_head.npz, the encoder and its tokenizer)
    <classifier dir>/active.json    {"id": ..., "previous": ...}: the pointer. Written last.

A candidate is built in a temporary folder and renamed into place, so a model folder either
exists complete or not at all; the manifest records every file's size so a damaged copy is
noticed. Switching the active model is one small atomic write, and the previous one is kept
for rolling back. The bundled model (``resources/models/note-classifier``) is never touched.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime, timezone
from typing import Dict, List, Optional

from typing import TYPE_CHECKING

from classify.features import FEATURES_VERSION
from classify.model_folder import ENV_DIR
from classify.types import LABELS

if TYPE_CHECKING:       # numpy is optional for the app; reading the pointer must not need it
    from classify.training.fitting import Candidate

logger = logging.getLogger(__name__)

HEAD_FILE = "span_head.npz"
MANIFEST_FILE = "manifest.json"
ACTIVE_FILE = "active.json"
KEEP_MODELS = 4


class RegistryError(RuntimeError):
    pass


def models_dir(classifier_dir: str) -> str:
    return os.path.join(classifier_dir, "models")


def model_path(classifier_dir: str, model_id: str) -> str:
    if not model_id or os.path.basename(model_id) != model_id or model_id.startswith("."):
        raise RegistryError("not a model id")
    return os.path.join(models_dir(classifier_dir), model_id)


def new_model_id(now: Optional[datetime] = None) -> str:
    return "m-" + (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")


def _write_json_atomic(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


# -- checking a folder --------------------------------------------------------------

def problem_with(folder: str) -> Optional[str]:
    """Why ``folder`` is not a usable model (``None`` when it is). Cheap: sizes, not hashes."""
    from classify.span_head import SPAN_FEATURES_VERSION

    manifest = _read_json(os.path.join(folder, MANIFEST_FILE))
    if manifest is None:
        return "no readable manifest"
    if int(manifest.get("features_version", -1)) != FEATURES_VERSION \
            or int(manifest.get("span_features_version", -1)) != SPAN_FEATURES_VERSION:
        return "built for other features"
    files = manifest.get("files")
    needed = {HEAD_FILE, str(manifest.get("encoder", {}).get("file", "")),
              str(manifest.get("encoder", {}).get("tokenizer", ""))}
    if not isinstance(files, dict) or not needed <= set(files) or "" in needed:
        return "the manifest does not list its files"
    for name, size in files.items():
        path = os.path.join(folder, os.path.basename(name))
        try:
            if os.path.getsize(path) != int(size):
                return f"{name} has the wrong size"
        except OSError:
            return f"{name} is missing"
    return None


def folder_manifest(folder: str) -> Optional[dict]:
    return _read_json(os.path.join(folder, MANIFEST_FILE))


# -- writing a candidate ------------------------------------------------------------

def write_candidate(classifier_dir: str, model_id: str, base_dir: str, candidate: "Candidate",
                    summary: Optional[dict] = None, parent: Optional[str] = None) -> str:
    """Build ``models/<model_id>/`` from the candidate head and the base model's encoder."""
    base = folder_manifest(base_dir)
    if base is None or "encoder" not in base:
        raise RegistryError("the model to build on has no readable manifest")
    from classify.span_head import SPAN_FEATURES_VERSION

    encoder = base["encoder"]
    final = model_path(classifier_dir, model_id)
    if os.path.exists(final):
        raise RegistryError(f"{model_id} already exists")
    os.makedirs(models_dir(classifier_dir), exist_ok=True)
    tmp = os.path.join(models_dir(classifier_dir), f".building-{model_id}")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        for name in {encoder["file"], encoder.get("tokenizer", "tokenizer.json")}:
            src = os.path.join(base_dir, os.path.basename(name))
            if not os.path.isfile(src):
                raise RegistryError(f"{name} is missing from the model to build on")
            shutil.copyfile(src, os.path.join(tmp, os.path.basename(name)))
        candidate.head.save(os.path.join(tmp, HEAD_FILE))
        files = {name: os.path.getsize(os.path.join(tmp, name)) for name in os.listdir(tmp)}
        manifest = {
            "format": 1, "id": model_id, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "parent": parent, "features_version": FEATURES_VERSION, "span_features_version": SPAN_FEATURES_VERSION,
            "encoder": {"file": os.path.basename(encoder["file"]),
                        "tokenizer": os.path.basename(encoder.get("tokenizer", "tokenizer.json")),
                        "max_len": int(encoder.get("max_len", 128))},
            "labels": list(LABELS), "use_context": candidate.use_context,
            "thresholds": {k: round(float(v), 4) for k, v in candidate.thresholds.items()},
            "modes": dict(candidate.modes), "label_status": dict(candidate.status),
            "trained_on": {"examples": candidate.examples, "notes": candidate.notes,
                           "accepted": candidate.positives, "turned_down": candidate.negatives},
            "summary": summary or {}, "files": files,
        }
        _write_json_atomic(os.path.join(tmp, MANIFEST_FILE), manifest)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


# -- the active model ---------------------------------------------------------------

def read_active(classifier_dir: str) -> Optional[dict]:
    return _read_json(os.path.join(classifier_dir, ACTIVE_FILE))


def active_dir(classifier_dir: str) -> Optional[str]:
    """The active model's folder, or ``None`` when none is set or it is damaged."""
    pointer = read_active(classifier_dir)
    if not pointer or not isinstance(pointer.get("id"), str):
        return None
    try:
        folder = model_path(classifier_dir, pointer["id"])
        reason = problem_with(folder)
    except (RegistryError, ImportError):
        return None
    if reason:
        logger.warning("Active highlight model is unusable (%s); using the bundled one", reason)
        return None
    return folder


def install(classifier_dir: str, model_id: str) -> None:
    folder = model_path(classifier_dir, model_id)
    reason = problem_with(folder)
    if reason:
        raise RegistryError(f"{model_id} cannot be installed: {reason}")
    current = read_active(classifier_dir) or {}
    previous = current.get("id") if current.get("id") != model_id else current.get("previous")
    _write_json_atomic(os.path.join(classifier_dir, ACTIVE_FILE), {
        "format": 1, "id": model_id, "previous": previous,
        "installed": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def clear_active(classifier_dir: str) -> None:
    """Go back to the bundled model (or the rules). Keeps the old one as ``previous``."""
    current = read_active(classifier_dir) or {}
    _write_json_atomic(os.path.join(classifier_dir, ACTIVE_FILE), {
        "format": 1, "id": None, "previous": current.get("id") or current.get("previous"),
        "installed": datetime.now(timezone.utc).isoformat(timespec="seconds")})


def rollback(classifier_dir: str) -> Optional[str]:
    """Make the previous model active again. Returns its id, or ``None`` if there is none."""
    current = read_active(classifier_dir) or {}
    previous = current.get("previous")
    if not isinstance(previous, str):
        return None
    folder = model_path(classifier_dir, previous)
    if problem_with(folder):
        return None
    _write_json_atomic(os.path.join(classifier_dir, ACTIVE_FILE), {
        "format": 1, "id": previous, "previous": current.get("id"),
        "installed": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return previous


def list_models(classifier_dir: str) -> List[str]:
    try:
        names = [n for n in os.listdir(models_dir(classifier_dir)) if not n.startswith(".")]
    except OSError:
        return []
    return sorted(n for n in names if os.path.isdir(os.path.join(models_dir(classifier_dir), n)))


def prune(classifier_dir: str, keep: int = KEEP_MODELS) -> List[str]:
    """Delete the oldest candidates, never the active or previous model. Candidates can be
    trained again; the review file they came from is never touched here."""
    pointer = read_active(classifier_dir) or {}
    protected = {pointer.get("id"), pointer.get("previous")}
    names = list_models(classifier_dir)
    removable = [n for n in names if n not in protected]
    extra = max(len(names) - max(keep, len(protected - {None})), 0)
    removed = []
    for name in removable[:extra]:
        shutil.rmtree(model_path(classifier_dir, name), ignore_errors=True)
        removed.append(name)
    for stale in os.listdir(models_dir(classifier_dir)) if os.path.isdir(models_dir(classifier_dir)) else []:
        if stale.startswith(".building-"):
            shutil.rmtree(os.path.join(models_dir(classifier_dir), stale), ignore_errors=True)
    return removed


def resolve_model_dir(bundled: str, classifier_dir: Optional[str]) -> str:
    """Which model folder the highlights should load: the environment override, else the
    model the user installed, else the bundled one."""
    override = os.environ.get(ENV_DIR)
    if override:
        return override
    if classifier_dir:
        chosen = active_dir(classifier_dir)
        if chosen:
            return chosen
    return bundled
