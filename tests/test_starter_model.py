"""dev_tools/classifier/make_starter_model.py end to end with a toy ONNX encoder (no download)."""
import importlib.util
import json
import os
import sys

import pytest

np = pytest.importorskip("numpy")
onnx = pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
pytest.importorskip("tokenizers")

from onnx import TensorProto, helper, numpy_helper  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_script():
    path = os.path.join(ROOT, "dev_tools", "classifier", "make_starter_model.py")
    spec = importlib.util.spec_from_file_location("make_starter_model", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def toy_encoder(folder, dim=16):
    """A real ONNX file: embedding lookup with a last_hidden_state output, plus a BERT vocab.txt."""
    words = set()
    for name in ("notes.txt", "spans.txt"):
        for line in open(os.path.join(ROOT, "dev_tools", "classifier_bench", "data", name), encoding="utf-8"):
            words.update(w.strip(".,;:!?()[]*\"'").lower() for w in line.split())
    vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]"] + sorted(w for w in words if w.isalpha())[:800]
    (folder / "vocab.txt").write_text("\n".join(vocab) + "\n", encoding="utf-8")
    table = np.random.default_rng(0).standard_normal((len(vocab), dim)).astype(np.float32)
    graph = helper.make_graph(
        [helper.make_node("Gather", ["table", "input_ids"], ["last_hidden_state"])], "toy",
        [helper.make_tensor_value_info(n, TensorProto.INT64, ["b", "t"])
         for n in ("input_ids", "attention_mask", "token_type_ids")],
        [helper.make_tensor_value_info("last_hidden_state", TensorProto.FLOAT, ["b", "t", dim])],
        [numpy_helper.from_array(table, "table")])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.save(model, str(folder / "toy.onnx"))
    return str(folder / "toy.onnx"), str(folder / "vocab.txt")


def test_the_script_builds_registers_and_activates_a_model_the_app_can_load(tmp_path):
    script = load_script()
    model, vocab = toy_encoder(tmp_path)
    classifier_dir = tmp_path / "classifier"
    assert script.main(["--model", model, "--tokenizer", vocab, "--classifier-dir", str(classifier_dir)]) == 0

    from classify.model_folder import load_span_engine
    from classify.training import registry
    active = registry.active_dir(str(classifier_dir))
    assert active and registry.problem_with(active) is None
    manifest = registry.folder_manifest(active)
    assert manifest["id"].startswith("starter-") and set(manifest["files"]) >= {"span_head.npz", "toy.onnx", "vocab.txt"}
    engine, reason = load_span_engine(active)
    assert engine is not None, reason
    # the app picks it before the (absent) bundled model
    assert registry.resolve_model_dir(str(tmp_path / "nothing-bundled"), str(classifier_dir)) == active


def test_no_install_registers_without_activating(tmp_path):
    script = load_script()
    model, vocab = toy_encoder(tmp_path)
    classifier_dir = tmp_path / "classifier"
    assert script.main(["--model", model, "--tokenizer", vocab, "--classifier-dir", str(classifier_dir),
                        "--no-install"]) == 0
    from classify.training import registry
    assert registry.active_dir(str(classifier_dir)) is None and len(registry.list_models(str(classifier_dir))) == 1


def test_a_download_that_returns_a_stub_is_refused(tmp_path, monkeypatch):
    script = load_script()
    import io
    monkeypatch.setattr(script.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"<html>sign in</html>"))
    with pytest.raises(SystemExit, match="not the file it should be"):
        script.download("https://example.com/x", str(tmp_path / "x"), 1000)
    assert not (tmp_path / "x").exists() and not (tmp_path / "x.part").exists()
    with pytest.raises(SystemExit, match="HTTPS"):
        script.download("http://example.com/x", str(tmp_path / "y"), 1)


def test_the_training_screen_can_build_on_the_starter_model(tmp_path):
    """The dialog trains on the encoder of the active model: the starter model must be a valid base."""
    script = load_script()
    model, vocab = toy_encoder(tmp_path)
    classifier_dir = tmp_path / "classifier"
    script.main(["--model", model, "--tokenizer", vocab, "--classifier-dir", str(classifier_dir)])
    from classify.training import registry
    base = registry.resolve_model_dir(str(tmp_path / "nothing"), str(classifier_dir))
    from classify.training.pipeline import default_encoder
    enc = default_encoder(base)
    assert enc.dim == 16
