"""dev_tools/classifier/build_model_pack.py: the folder CI ships as the optional ``model`` pack (toy encoder, no download)."""
import hashlib
import importlib.util
import json
import os

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
pytest.importorskip("tokenizers")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *relative))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


script = _load("build_model_pack_under_test", ("dev_tools", "classifier", "build_model_pack.py"))
toy = _load("starter_test_helpers", ("tests", "test_starter_model.py"))


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@pytest.fixture
def encoder(tmp_path):
    folder = tmp_path / "enc"
    folder.mkdir()
    return toy.toy_encoder(folder)


def sources_file(tmp_path, model_pin=None, tokenizer_pin=None):
    data = {"format": 1, "id": "toy", "repo": "example/toy", "revision": "main",
            "files": {"model": {"path": "onnx/toy.onnx", "min_bytes": 10, "sha256": model_pin},
                      "tokenizer": {"path": "vocab.txt", "min_bytes": 10, "sha256": tokenizer_pin}}}
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_a_built_folder_is_a_complete_model_the_app_can_load(tmp_path, encoder):
    model, vocab = encoder
    out = tmp_path / "pack"
    assert script.main(["--out", str(out), "--model", model, "--tokenizer", vocab,
                        "--sources", sources_file(tmp_path)]) == 0
    from classify.model_folder import load_span_engine
    from classify.training import registry
    assert registry.problem_with(str(out)) is None
    manifest = registry.folder_manifest(str(out))
    assert manifest["id"] == "bundled-toy" and manifest["parent"] is None
    assert set(manifest["files"]) == {"span_head.npz", "toy.onnx", "vocab.txt"}
    assert manifest["files"]["toy.onnx"] == os.path.getsize(out / "toy.onnx")
    assert manifest["source"]["sha256"] == {"model": sha(model), "tokenizer": sha(vocab)}
    engine, reason = load_span_engine(str(out))
    assert engine is not None, reason
    # the app falls back to it when the profile holds no model of its own
    assert registry.resolve_model_dir(str(out), str(tmp_path / "no-profile-models")) == str(out)


def test_the_same_inputs_give_the_same_folder(tmp_path, encoder):
    """Packs are rebuilt only when their inputs change: a build that differed run to run would look like an update."""
    model, vocab = encoder
    one, two = tmp_path / "one", tmp_path / "two"
    for out in (one, two):
        assert script.main(["--out", str(out), "--model", model, "--tokenizer", vocab,
                            "--sources", sources_file(tmp_path)]) == 0
    assert sorted(os.listdir(one)) == sorted(os.listdir(two))
    for name in os.listdir(one):
        assert sha(one / name) == sha(two / name), name


def test_nothing_is_written_when_the_result_does_not_verify(tmp_path, encoder, monkeypatch, capsys):
    model, vocab = encoder
    out = tmp_path / "pack"

    def refuse(folder):
        raise script.BuildError("pretend the model does not load")

    monkeypatch.setattr(script, "verify", refuse)
    assert script.main(["--out", str(out), "--model", model, "--tokenizer", vocab,
                        "--sources", sources_file(tmp_path)]) == 1
    assert "pretend the model does not load" in capsys.readouterr().err
    assert not out.exists()
    assert [n for n in os.listdir(tmp_path) if n.startswith(".building-")] == []


def test_an_existing_output_folder_is_refused_and_left_alone(tmp_path, encoder, capsys):
    model, vocab = encoder
    out = tmp_path / "pack"
    out.mkdir()
    (out / "keep.txt").write_text("mine", encoding="utf-8")
    assert script.main(["--out", str(out), "--model", model, "--tokenizer", vocab,
                        "--sources", sources_file(tmp_path)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert os.listdir(out) == ["keep.txt"]


def test_verify_rejects_a_damaged_folder(tmp_path, encoder, capsys):
    model, vocab = encoder
    out = tmp_path / "pack"
    script.main(["--out", str(out), "--model", model, "--tokenizer", vocab, "--sources", sources_file(tmp_path)])
    assert script.main(["--verify", str(out)]) == 0
    os.remove(out / "span_head.npz")
    assert script.main(["--verify", str(out)]) == 1
    assert "span_head.npz" in capsys.readouterr().err
    # a file that is the wrong size is a damaged copy too
    script.main(["--out", str(tmp_path / "pack2"), "--model", model, "--tokenizer", vocab,
                 "--sources", sources_file(tmp_path)])
    with open(tmp_path / "pack2" / "vocab.txt", "ab") as handle:
        handle.write(b"extra")
    assert script.main(["--verify", str(tmp_path / "pack2")]) == 1


# -- pins and downloads ---------------------------------------------------------------------------------------

def make_cache(tmp_path, content=b"x" * 64):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "toy.onnx").write_bytes(content)
    (cache / "vocab.txt").write_bytes(content + b"v")
    return cache


def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("tried to download")
    monkeypatch.setattr(script.starter, "download", boom)


def test_a_pinned_file_that_matches_is_used_without_downloading(tmp_path, monkeypatch):
    cache = make_cache(tmp_path)
    no_network(monkeypatch)
    sources = script.load_sources(sources_file(tmp_path, sha(cache / "toy.onnx"), sha(cache / "vocab.txt")))
    model, tok, hashes = script.fetch(sources, str(cache), require_pins=True)
    assert (model, tok) == (str(cache / "toy.onnx"), str(cache / "vocab.txt"))
    assert hashes == {"model": sha(cache / "toy.onnx"), "tokenizer": sha(cache / "vocab.txt")}


def test_a_download_that_differs_from_its_pin_is_refused_and_not_kept(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    sources = script.load_sources(sources_file(tmp_path, "0" * 64, "1" * 64))

    def fake_download(url, target, minimum):
        assert url == "https://huggingface.co/example/toy/resolve/main/onnx/toy.onnx"
        with open(target, "wb") as handle:
            handle.write(b"tampered" * 10)
        return hashlib.sha256(b"tampered" * 10).hexdigest()

    monkeypatch.setattr(script.starter, "download", fake_download)
    with pytest.raises(script.BuildError, match="is not the pinned"):
        script.fetch(sources, str(cache), require_pins=False)
    assert not (cache / "toy.onnx").exists()


def test_a_cached_file_that_no_longer_matches_the_pin_is_fetched_again(tmp_path, monkeypatch):
    cache = make_cache(tmp_path, b"old" * 30)
    good = b"good" * 30
    sources = script.load_sources(sources_file(tmp_path, hashlib.sha256(good).hexdigest(),
                                               hashlib.sha256(good).hexdigest()))
    fetched = []

    def fake_download(url, target, minimum):
        fetched.append(os.path.basename(target))
        with open(target, "wb") as handle:
            handle.write(good)
        return hashlib.sha256(good).hexdigest()

    monkeypatch.setattr(script.starter, "download", fake_download)
    script.fetch(sources, str(cache), require_pins=True)
    assert sorted(fetched) == ["toy.onnx", "vocab.txt"]


def test_an_unpinned_file_warns_with_the_hash_to_pin(tmp_path, monkeypatch, capsys):
    cache = make_cache(tmp_path)
    no_network(monkeypatch)
    sources = script.load_sources(sources_file(tmp_path))
    script.fetch(sources, str(cache), require_pins=False)
    out = capsys.readouterr().out
    assert "::warning::" in out and sha(cache / "toy.onnx") in out and sha(cache / "vocab.txt") in out


def test_require_pins_refuses_an_unpinned_file(tmp_path, monkeypatch):
    cache = make_cache(tmp_path)
    no_network(monkeypatch)
    with pytest.raises(script.BuildError, match="no sha256 pinned"):
        script.fetch(script.load_sources(sources_file(tmp_path)), str(cache), require_pins=True)


def test_the_sources_file_is_validated(tmp_path):
    for bad in ("not-a-hash", "A" * 64, "0" * 63):
        with pytest.raises(script.BuildError, match="64 lowercase hex"):
            script.load_sources(sources_file(tmp_path, bad))
    broken = tmp_path / "broken.json"
    broken.write_text('{"files": {"model": {}}}', encoding="utf-8")
    with pytest.raises(script.BuildError, match="'model' and a 'tokenizer'"):
        script.load_sources(str(broken))
    with pytest.raises(script.BuildError, match="cannot read"):
        script.load_sources(str(tmp_path / "missing.json"))


def test_the_committed_sources_file_is_valid_and_points_at_https():
    sources = script.load_sources()
    for kind in ("model", "tokenizer"):
        assert script.url_for(sources, kind).startswith("https://huggingface.co/")
