"""Builds the folder that CI ships as the optional ``model`` pack (installed to ``resources/models/note-classifier``).

    python dev_tools/classifier/build_model_pack.py --out model-folder            # what CI runs
    python dev_tools/classifier/build_model_pack.py --verify model-folder         # load it and classify a sample
    python dev_tools/classifier/build_model_pack.py --out x --model m.onnx --tokenizer t.json   # your own files

The folder is the starter model of ``make_starter_model.py`` (a small public encoder plus a word head trained on the
labelled blocks in ``classifier_bench/data``), but built for everyone instead of one profile: the updater installs it
next to the app, and the app uses it as the bundled model until the user trains and installs their own (the registry
in the profile always wins, see ``classify/training/registry.resolve_model_dir``).

The encoder comes from ``dev_tools/classifier/model-sources.json``. A file with a ``sha256`` there is refused when the download
differs; without one the build still runs but says so and prints the hashes to paste in, because the first build has
nothing to compare against. A finished folder must pass ``problem_with`` (every file listed with its size) and load
as an engine that classifies a sentence, or nothing is written to ``--out``.

Needs numpy, onnxruntime and tokenizers (``packaging/ml-requirements.txt``).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import make_starter_model as starter  # noqa: E402

SOURCES = os.path.join(HERE, "model-sources.json")
SAMPLE = "Definition: a vector space is a set that is closed under addition and scaling. TODO: check the proof?"


class BuildError(RuntimeError):
    pass


def load_sources(path: str = SOURCES) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise BuildError(f"cannot read {path}: {exc}") from exc
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict) or set(files) != {"model", "tokenizer"}:
        raise BuildError(f"{path} must describe a 'model' and a 'tokenizer' file")
    for kind, spec in files.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("path"), str) or not isinstance(spec.get("min_bytes"), int):
            raise BuildError(f"{path}: '{kind}' needs a path and min_bytes")
        pin = spec.get("sha256")
        if pin is not None and not (isinstance(pin, str) and len(pin) == 64 and set(pin) <= set("0123456789abcdef")):
            raise BuildError(f"{path}: the sha256 of '{kind}' is not 64 lowercase hex digits")
    for key in ("id", "repo", "revision"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise BuildError(f"{path} has no '{key}'")
    return data


def url_for(sources: dict, kind: str) -> str:
    return f"https://huggingface.co/{sources['repo']}/resolve/{sources['revision']}/{sources['files'][kind]['path']}"


def check_pin(kind: str, path: str, digest: str, pin: str | None, require: bool) -> None:
    """A pinned file must match; an unpinned one is allowed unless ``require``. A mismatching cached file is deleted so
    the next run fetches it again instead of failing the same way."""
    if pin is None:
        if require:
            raise BuildError(f"{kind}: no sha256 pinned in dev_tools/classifier/model-sources.json (sha256 {digest})")
        print(f"::warning::{kind} is not pinned in dev_tools/classifier/model-sources.json; add \"sha256\": \"{digest}\"")
        return
    if digest != pin:
        try:
            os.remove(path)
        except OSError:
            pass
        raise BuildError(f"{kind}: sha256 {digest} is not the pinned {pin}; the file changed upstream or is not the "
                         "one that was reviewed")


def fetch(sources: dict, cache: str, require_pins: bool) -> tuple[str, str, dict]:
    """(model path, tokenizer path, {kind: sha256}) with both files downloaded (or taken from ``cache``) and pinned."""
    paths, hashes = {}, {}
    for kind, spec in sources["files"].items():
        path = os.path.join(cache, os.path.basename(spec["path"]))
        if os.path.isfile(path):
            digest = starter.sha256_file(path)
            # a cached file that is no longer the pinned one is not trusted: fetch it again
            if spec.get("sha256") and digest != spec["sha256"]:
                os.remove(path)
        if not os.path.isfile(path):
            digest = starter.download(url_for(sources, kind), path, spec["min_bytes"])
        check_pin(kind, path, digest, spec.get("sha256"), require_pins)
        paths[kind], hashes[kind] = path, digest
    return paths["model"], paths["tokenizer"], hashes


def finalize(folder: str, source: dict) -> dict:
    """Add the id, the size of every file and where the encoder came from to the manifest ``train_span_head`` wrote.
    Nothing here depends on the time or the machine, so the same inputs give the same manifest."""
    from classify.training import registry

    manifest = registry.folder_manifest(folder)
    if manifest is None:
        raise BuildError("the trained folder has no readable manifest.json")
    manifest["id"] = f"bundled-{source['id']}"
    manifest["parent"] = None
    manifest["files"] = {n: os.path.getsize(os.path.join(folder, n)) for n in sorted(os.listdir(folder))
                         if n != registry.MANIFEST_FILE}
    manifest["source"] = source
    registry._write_json_atomic(os.path.join(folder, registry.MANIFEST_FILE), manifest)
    return manifest


def verify(folder: str) -> None:
    """The folder must be a usable model: complete by its own manifest, loadable, and able to classify a sentence."""
    from classify.model_folder import load_span_engine
    from classify.text import clean_text
    from classify.training import registry
    from classify.types import BlockInfo

    problem = registry.problem_with(folder)
    if problem:
        raise BuildError(f"not a usable model folder: {problem}")
    engine, reason = load_span_engine(folder)
    if engine is None:
        raise BuildError(f"the model does not load: {reason}")
    results = engine.classify([BlockInfo(text=clean_text(SAMPLE), pos=0, n_in_note=1)])
    if len(results) != 1:
        raise BuildError("the engine did not return one result for one block")


def build(model: str, tokenizer: str, out: str, source: dict, threshold: float = 0.3) -> dict:
    """Train, finalize and verify in a temporary folder, then move it to ``out`` (which must not exist)."""
    if os.path.exists(out):
        raise BuildError(f"{out} already exists")
    parent = os.path.dirname(os.path.abspath(out))
    os.makedirs(parent, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".building-model-", dir=parent)
    work = os.path.join(tmp, "model")
    try:
        starter.train_folder(model, tokenizer, work, threshold)
        manifest = finalize(work, source)
        verify(work)
        os.replace(work, out)
        return manifest
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", help="folder to create (must not exist)")
    ap.add_argument("--verify", metavar="DIR", help="only check that DIR loads and classifies, then exit")
    ap.add_argument("--sources", default=SOURCES, help="model-sources.json (default %(default)s)")
    ap.add_argument("--cache", default=starter.CACHE, help="where downloads are kept (default %(default)s)")
    ap.add_argument("--require-pins", action="store_true", help="fail unless every download has a pinned sha256")
    ap.add_argument("--model", help="your own ONNX encoder instead of downloading one")
    ap.add_argument("--tokenizer", help="its tokenizer.json (or vocab.txt)")
    ap.add_argument("--threshold", type=float, default=0.3)
    args = ap.parse_args(argv)

    try:
        import numpy, onnxruntime, tokenizers  # noqa: E401,F401
    except ImportError as exc:
        print(f"missing {exc.name}: pip install -r packaging/ml-requirements.txt", file=sys.stderr)
        return 1
    try:
        if args.verify:
            verify(args.verify)
            print(f"{args.verify}: loads and classifies")
            return 0
        if not args.out:
            ap.error("--out is required (or --verify)")
        sources = load_sources(args.sources)
        if bool(args.model) != bool(args.tokenizer):
            ap.error("give both --model and --tokenizer")
        if args.model:
            model, tok = args.model, args.tokenizer
            hashes = {"model": starter.sha256_file(model), "tokenizer": starter.sha256_file(tok)}
        else:
            model, tok, hashes = fetch(sources, args.cache, args.require_pins)
        source = {"id": sources["id"], "repo": sources["repo"], "revision": sources["revision"],
                  "files": {k: sources["files"][k]["path"] for k in sources["files"]}, "sha256": hashes}
        manifest = build(model, tok, args.out, source, args.threshold)
    except BuildError as exc:
        print(f"build_model_pack: {exc}", file=sys.stderr)
        return 1
    size = sum(manifest["files"].values())
    print(f"wrote {args.out}: {manifest['id']}, {len(manifest['files'])} files, {size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
