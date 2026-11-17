"""One command that gives Quick Notes a first highlight model to run and to train from.

    python dev_tools/classifier/make_starter_model.py            # download, train, install into your profile
    python dev_tools/classifier/make_starter_model.py --no-install --out ./starter     # only build the folder

What it does:
  1. Downloads a small public encoder (all-MiniLM-L6-v2, int8 ONNX, about 23 MB) and its tokenizer from Hugging Face
     into ``dev_tools/classifier/.cache`` (gitignored). Nothing is sent anywhere; the files are only fetched.
  2. Trains the word head on the labelled blocks in ``classifier_bench/data`` (``notes.txt``, ``spans.txt``) with
     ``train_span_head.py``. It is a starting point written by Claude, not your notes: the Train highlights screen
     improves it from your own reviews, and only installs a new head that beats it on held-out notes.
  3. Writes the folder in the layout the app's model registry expects (``manifest.json`` with the sizes of its files)
     and makes it the active model in ``<profile>/classifier``.

The Train highlights screen builds new heads on the encoder in the active model, so without a model like this one
there is nothing for it to train on. Needs numpy, onnxruntime and tokenizers (``pip install numpy onnxruntime tokenizers``
when running from source; the installed app gets them from the optional "Highlight training" component).

Use ``--model`` and ``--tokenizer`` to give your own files instead of downloading (any BERT-style ONNX encoder with a
``last_hidden_state`` output). ``QUICKNOTES_PROFILE`` / ``QUICKNOTES_DATA_DIR`` choose the profile as usual; on Windows
the installed app's profile is the ``prod`` one, so run it with no environment set. ``--classifier-dir`` overrides the
destination folder directly.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

REPO = "Xenova/all-MiniLM-L6-v2"
FILES = {"model": "onnx/model_quantized.onnx", "tokenizer": "tokenizer.json"}
CACHE = os.path.join(HERE, ".cache")
DATA = os.path.join(ROOT, "dev_tools", "classifier_bench", "data")
MIN_BYTES = {"model": 5_000_000, "tokenizer": 100_000}      # a short file is an error page, not the model


def url_for(kind: str, repo: str = REPO) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{FILES[kind]}"


def download(url: str, target: str, minimum: int) -> str:
    """Fetch ``url`` (HTTPS only) to ``target`` through a temporary file; returns the SHA-256."""
    if not url.startswith("https://"):
        raise SystemExit(f"refusing a non-HTTPS address: {url}")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    part = target + ".part"
    digest = hashlib.sha256()
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
    size = os.path.getsize(part)
    if size < minimum:
        os.remove(part)
        raise SystemExit(f"{url} returned {size} bytes, less than the {minimum} expected; not the file it should be")
    os.replace(part, target)
    return digest.hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def train_folder(model: str, tokenizer: str, out: str, threshold: float = 0.3) -> None:
    """Train the word head on the labelled blocks in ``classifier_bench/data`` and write the model folder to ``out``
    (``train_span_head.py``'s layout). Shared with ``build_model_pack.py``, which builds the same folder in CI."""
    import train_span_head
    argv = ["train_span_head.py", "--model", model, "--vocab", tokenizer, "--out", out,
            "--labelled", os.path.join(DATA, "notes.txt"),
            "--spans", os.path.join(DATA, "spans.txt"), "--threshold", str(threshold)]
    saved, sys.argv = sys.argv, argv
    try:
        train_span_head.main()
    finally:
        sys.argv = saved


def register(folder: str, classifier_dir: str, model_id: str | None = None, install: bool = True,
             source: dict | None = None) -> str:
    """Turn a folder written by ``train_span_head.py`` into ``<classifier_dir>/models/<id>`` (manifest gets ``id`` and
    the size of every file) and, with ``install``, make it the active model. Returns the model id."""
    from classify.training import registry

    manifest = registry.folder_manifest(folder)
    if manifest is None:
        raise SystemExit(f"{folder} has no readable manifest.json")
    model_id = model_id or "starter-" + registry.new_model_id()
    final = registry.model_path(classifier_dir, model_id)
    if os.path.exists(final):
        raise SystemExit(f"{final} already exists")
    os.makedirs(registry.models_dir(classifier_dir), exist_ok=True)
    tmp = os.path.join(registry.models_dir(classifier_dir), f".building-{model_id}")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(folder, tmp)
    try:
        manifest["id"] = model_id
        manifest["parent"] = None
        manifest["files"] = {n: os.path.getsize(os.path.join(tmp, n)) for n in sorted(os.listdir(tmp))
                             if n != registry.MANIFEST_FILE}
        if source:
            manifest["source"] = source
        registry._write_json_atomic(os.path.join(tmp, registry.MANIFEST_FILE), manifest)
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    problem = registry.problem_with(final)
    if problem:
        shutil.rmtree(final, ignore_errors=True)
        raise SystemExit(f"the model folder is not usable: {problem}")
    if install:
        registry.install(classifier_dir, model_id)
    return model_id


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", help="your own int8/fp32 ONNX encoder instead of downloading one")
    ap.add_argument("--tokenizer", help="its tokenizer.json (or vocab.txt)")
    ap.add_argument("--repo", default=REPO, help="Hugging Face repository to download from (default %(default)s)")
    ap.add_argument("--out", help="also keep the built folder here")
    ap.add_argument("--classifier-dir", help="destination instead of <profile>/classifier")
    ap.add_argument("--no-install", action="store_true", help="register the model but do not make it active")
    ap.add_argument("--threshold", type=float, default=0.3)
    args = ap.parse_args(argv)

    try:
        import numpy, onnxruntime, tokenizers  # noqa: E401,F401
    except ImportError as exc:
        print(f"missing {exc.name}: pip install numpy onnxruntime tokenizers", file=sys.stderr)
        return 1

    source = None
    if args.model or args.tokenizer:
        if not (args.model and args.tokenizer):
            print("give both --model and --tokenizer", file=sys.stderr)
            return 1
        model, tok = args.model, args.tokenizer
        source = {"files": [os.path.basename(model), os.path.basename(tok)]}
    else:
        model = os.path.join(CACHE, os.path.basename(FILES["model"]))
        tok = os.path.join(CACHE, FILES["tokenizer"])
        hashes = {}
        for kind, path in (("model", model), ("tokenizer", tok)):
            if not os.path.isfile(path):
                hashes[kind] = download(url_for(kind, args.repo), path, MIN_BYTES[kind])
            else:
                hashes[kind] = sha256_file(path)
        source = {"repo": args.repo, "sha256": hashes}

    built = args.out or tempfile.mkdtemp(prefix="qn-starter-")
    if os.path.exists(built):
        shutil.rmtree(built)
    train_folder(model, tok, built, args.threshold)

    if args.classifier_dir:
        classifier_dir = args.classifier_dir
    else:
        from utils.paths import get_classifier_dir
        classifier_dir = str(get_classifier_dir())
    model_id = register(built, classifier_dir, install=not args.no_install, source=source)
    print(f"model {model_id} {'installed' if not args.no_install else 'registered'} in {classifier_dir}")
    if not args.out:
        shutil.rmtree(built, ignore_errors=True)
    print("Restart Quick Notes, then open Settings > Editor > Train highlights.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
