"""The optional "ml" pack: finding it, refusing one built for another Python, putting it on sys.path."""
import json
import sys

import pytest

from classify.training import environment
from dev_tools import make_release as mr
from utils import optional_python as op


def make_pack(folder, python=None, platform=None, **extra):
    folder.mkdir(parents=True, exist_ok=True)
    data = {"python": python or op.python_tag(), "platform": platform or sys.platform}
    data.update(extra)
    (folder / op.MARKER).write_text(json.dumps(data), encoding="utf-8")
    return folder


@pytest.fixture
def clean(monkeypatch, tmp_path):
    """No resources folder anywhere, and sys.path put back afterwards."""
    monkeypatch.delenv(op.ENV_DIR, raising=False)
    monkeypatch.setattr(op.resources, "candidate_dirs", lambda: [tmp_path / "res"])
    monkeypatch.setattr(sys, "path", list(sys.path))
    return tmp_path


def test_without_a_pack_nothing_happens(clean):
    before = list(sys.path)
    assert op.find_pack() is None and op.activate() is None
    assert sys.path == before
    assert op.describe() == {"folder": None, "marker": None}


def test_a_pack_in_the_resources_folder_is_added_to_the_end_of_the_path_once(clean):
    pack = make_pack(clean / "res" / "ml")
    assert op.activate() == pack
    assert op.activate() == pack
    assert sys.path[-1] == str(pack) and sys.path.count(str(pack)) == 1


def test_a_pack_built_for_another_python_or_platform_is_ignored(clean):
    pack = make_pack(clean / "res" / "ml", python="cp399")
    assert op.find_pack() is None and str(pack) not in sys.path
    make_pack(pack, platform="plan9")
    assert op.activate() is None


def test_a_folder_without_a_readable_marker_is_ignored(clean):
    pack = clean / "res" / "ml"
    pack.mkdir(parents=True)
    assert op.find_pack() is None
    (pack / op.MARKER).write_text("not json", encoding="utf-8")
    assert op.find_pack() is None
    (pack / op.MARKER).write_text("[1]", encoding="utf-8")
    assert op.find_pack() is None


def test_the_environment_override_wins(clean, monkeypatch):
    other = make_pack(clean / "elsewhere")
    make_pack(clean / "res" / "ml")
    monkeypatch.setenv(op.ENV_DIR, str(other))
    assert op.find_pack() == other


def test_an_installed_pack_makes_its_packages_importable(clean, monkeypatch):
    pack = make_pack(clean / "res" / "ml")
    (pack / "qn_fake_ml_lib.py").write_text("VALUE = 7\n", encoding="utf-8")
    monkeypatch.delitem(sys.modules, "qn_fake_ml_lib", raising=False)
    with pytest.raises(ImportError):
        import qn_fake_ml_lib  # noqa: F401
    op.activate()
    import qn_fake_ml_lib
    assert qn_fake_ml_lib.VALUE == 7


def test_the_training_check_activates_the_pack_before_looking(clean, monkeypatch):
    pack = make_pack(clean / "res" / "ml")
    seen = []
    import importlib.util as util
    real = util.find_spec

    def spy(name, *a):
        seen.append(str(pack) in sys.path)
        return real(name, *a)

    monkeypatch.setattr(util, "find_spec", spy)
    environment.missing_packages()
    assert seen and all(seen)


def test_the_message_points_at_the_optional_component():
    text = environment.explain(["numpy"])
    assert "Highlight training" in text and "pip install numpy" in text


# -- the CI side: the marker next to the installed packages ---------------------------------------------------

def fake_site(folder, names=("numpy-2.5.5", "onnxruntime-1.32.0", "tokenizers-0.23.3", "typing_extensions-4.16.0")):
    for n in names:
        (folder / f"{n}.dist-info").mkdir(parents=True)
    return folder


def test_ci_writes_a_marker_this_app_accepts(tmp_path):
    site = fake_site(tmp_path / "site")
    data = mr.ml_marker(site, op.python_tag())
    assert data["packages"]["numpy"] == "2.5.5" and data["packages"]["typing-extensions"] == "4.16.0"
    assert json.loads((site / "ml.json").read_text(encoding="utf-8")) == data
    assert op.read_marker(site) == data
    assert op.compatible(site, platform=data["platform"])


def test_ci_refuses_a_pack_missing_one_of_the_three(tmp_path):
    site = fake_site(tmp_path / "site", names=("numpy-2.5.5", "onnxruntime-1.32.0"))
    with pytest.raises(mr.ReleaseError, match="tokenizers"):
        mr.ml_marker(site, "cp312")
    assert not (site / "ml.json").exists()


def test_the_pinned_requirements_name_the_three_libraries_exactly():
    from pathlib import Path
    lines = [l.split("#")[0].strip() for l in
             (Path(__file__).resolve().parent.parent / "packaging" / "ml-requirements.txt").read_text().splitlines()]
    pins = {l.split("==")[0]: l.split("==")[1] for l in lines if l}
    assert all(v and "==" not in v for v in pins.values())
    assert {"numpy", "onnxruntime", "tokenizers"} <= set(pins)
