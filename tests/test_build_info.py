"""utils.build_info: the CI-written build stamp and its fallbacks."""
from __future__ import annotations

import json

import pytest

from utils import build_info


def _write(tmp_path, data, raw=False):
    p = tmp_path / "build_info.json"
    p.write_text(data if raw else json.dumps(data), encoding="utf-8")
    return p


def test_valid_stamp(tmp_path):
    p = _write(tmp_path, {"number": 42, "label": "main build 42", "branch": "main", "commit": "abc"})
    assert build_info.load_stamp(p) == {"number": 42, "label": "main build 42", "branch": "main", "commit": "abc"}


def test_optional_fields_are_optional_and_type_checked(tmp_path):
    assert build_info.load_stamp(_write(tmp_path, {"number": 0, "label": "x"})) == {"number": 0, "label": "x"}
    got = build_info.load_stamp(_write(tmp_path, {"number": 1, "label": "x", "branch": 5, "commit": None}))
    assert got == {"number": 1, "label": "x"}


def test_utf8_bom_is_tolerated(tmp_path):
    p = tmp_path / "b.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"number": 3, "label": "l"}).encode())
    assert build_info.load_stamp(p)["number"] == 3


@pytest.mark.parametrize("data", [
    {"number": -1, "label": "x"},
    {"number": True, "label": "x"},
    {"number": "7", "label": "x"},
    {"number": 7.0, "label": "x"},
    {"number": 7, "label": 7},
    {"number": 7},
    {"label": "x"},
    [1, 2],
    "text",
])
def test_invalid_shapes_are_rejected(tmp_path, data):
    assert build_info.load_stamp(_write(tmp_path, data)) is None


def test_missing_and_garbage_files(tmp_path):
    assert build_info.load_stamp(tmp_path / "nope.json") is None
    assert build_info.load_stamp(_write(tmp_path, "{not json", raw=True)) is None
    (tmp_path / "bin.json").write_bytes(b"\xff\xfe\x00garbage")
    assert build_info.load_stamp(tmp_path / "bin.json") is None
    assert build_info.load_stamp(tmp_path) is None   # a directory


def test_import_reads_stamp_beside_project_root(tmp_path):
    """Real import in a fresh interpreter with a stamp placed where the module looks for it."""
    import subprocess
    import sys
    from pathlib import Path

    root = Path(build_info.__file__).resolve().parent.parent
    target = root / "build_info.json"
    assert not target.exists(), "a stray build_info.json is in the checkout"
    target.write_text(json.dumps({"number": 77, "label": "x build 77", "branch": "x", "commit": "c0ffee"}),
                      encoding="utf-8")
    try:
        out = subprocess.run(
            [sys.executable, "-c",
             "import json; from utils import build_info as b; print(json.dumps(b.current()))"],
            cwd=root, capture_output=True, text=True, check=True).stdout
        info = json.loads(out)
        assert info["number"] == 77 and info["label"] == "x build 77"
        assert info["branch"] == "x" and info["commit"] == "c0ffee"
        target.write_text("garbage", encoding="utf-8")
        out = subprocess.run(
            [sys.executable, "-c",
             "import json; from utils import build_info as b; print(json.dumps(b.current()))"],
            cwd=root, capture_output=True, text=True, check=True).stdout
        info = json.loads(out)
        assert info["number"] == build_info.BUILD_NUMBER and "branch" not in info and "commit" not in info
    finally:
        target.unlink()


def test_current_keeps_its_keys_and_branch_only_when_known(monkeypatch):
    monkeypatch.setattr(build_info, "BUILD_BRANCH", None)
    monkeypatch.setattr(build_info, "BUILD_COMMIT", None)
    assert set(build_info.current()) == {"number", "label", "path", "pid"}
    monkeypatch.setattr(build_info, "BUILD_BRANCH", "main")
    monkeypatch.setattr(build_info, "BUILD_COMMIT", "abc")
    info = build_info.current()
    assert info["branch"] == "main" and info["commit"] == "abc"


def test_mismatch_message_still_compares_numbers_not_labels(monkeypatch):
    ours = {"number": 42, "label": "main build 42", "path": "/a", "branch": "main", "commit": "abc"}
    assert build_info.mismatch_message({"number": 42, "label": "other", "path": "/a"}, ours) is None
    assert "older build" in build_info.mismatch_message({"number": 41, "path": "/a"}, ours)
