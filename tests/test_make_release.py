import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dev_tools"))
import make_release as mr  # noqa: E402


# -- slug / stamp --------------------------------------------------------------------------------

@pytest.mark.parametrize("branch,expected", [
    ("main", "main"),
    ("feature/Add-Tables", "feature-add-tables"),
    ("inline-equation-support-(this-seems-is-goingnto-take-a-while)", "inline-equation-support-this-seems-is-go"),
    ("  ", "branch"),
    ("ÄÖ日本", "branch"),
    ("a" * 100, "a" * 40),
    ("v1.2/x", "v1.2-x"),
])
def test_slug(branch, expected):
    assert mr.slug(branch) == expected
    assert len(mr.slug(branch)) <= 40


def test_slug_never_ends_with_a_dash_after_truncation():
    assert not mr.slug("a" * 39 + "/b").endswith("-")


def test_stamp(tmp_path):
    out = tmp_path / "s.json"
    mr.stamp(7, "main", "abc", out)
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "number": 7, "label": "main build 7", "branch": "main", "commit": "abc"}
    assert b"\r" not in out.read_bytes()


# -- assemble ---------------------------------------------------------------------------------------

def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    for rel in ("main.py", "app/a.py", "ui/u.py", "storage/s.py", "equations/e.py", "models/m.py",
                "pdfexport/p.py", "shortcuts/s.py", "utils/u.py", "webhost/w.py", "requirements.txt",
                "packaging/QuickNotes.spec", "resources/icons/i.svg", "native/ratex_bridge/lib.rs",
                "native/webhost/p.cs", "webui/index.html", "setup/s.cs"):
        f = r / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{rel}\n", encoding="utf-8")
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


@pytest.fixture
def built(tmp_path):
    b = tmp_path / "built"
    files = {
        "ratex-dll/quick_notes_ratex_bridge.dll": b"dll",
        "webhost-exe/QuickNotes.WebHost.exe": b"host",
        "webui-dist/index.html": b"<html>",
        "webui-dist/assets/x.js": b"js",
        "app/QuickNotes.exe": b"exe",
        "app/_internal/lib.bin": b"lib",
        "updater/QuickNotesUpdater.exe": b"upd",
        "installer/QuickNotesSetup.exe": b"setup",
        "installer/installer.config.json": b'{"repository": "o/r"}',
    }
    for rel, data in files.items():
        f = b / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return b


def run(built, repo, out, build=42):
    return mr.assemble(built, out, "o/r", "main", build, "c" * 40, "2026-11-10T19:00:00Z", repo)


def test_manifest_shape_and_values(built, repo, tmp_path):
    out = tmp_path / "out"
    m = run(built, repo, out)
    on_disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk == m
    assert list(on_disk) == ["format", "repository", "branch", "build", "commit", "builtAt", "label",
                             "groups", "packs", "requirements"]
    assert on_disk["build"] == 42 and on_disk["label"] == "main build 42"
    assert [c["id"] for c in on_disk["packs"]] == ["core", "equations", "host", "web", "updater"]
    for c in on_disk["packs"]:
        z = out / c["file"]
        assert c["file"] == f"{c['id']}-42.zip"
        assert c["size"] == z.stat().st_size
        assert c["sha256"] == hashlib.sha256(z.read_bytes()).hexdigest()
        assert c["installedSize"] == sum(i.file_size for i in zipfile.ZipFile(z).infolist())
        assert len(c["inputsHash"]) == 64
    assert "group" not in on_disk["packs"][0]
    assert on_disk["packs"][2]["group"] == "editors" and on_disk["packs"][2]["required"] is False
    assert (out / "tag.txt").read_text() == "build-main-42"
    assert (out / "QuickNotesSetup.exe").read_bytes() == b"setup"
    assert (out / "installer.config.json").read_bytes() == b'{"repository": "o/r"}'
    assert b"\r" not in (out / "manifest.json").read_bytes()


def test_zip_layout_has_files_at_the_root(built, repo, tmp_path):
    out = tmp_path / "out"
    run(built, repo, out)
    assert sorted(zipfile.ZipFile(out / "web-42.zip").namelist()) == ["assets/x.js", "index.html"]
    assert sorted(zipfile.ZipFile(out / "core-42.zip").namelist()) == ["QuickNotes.exe", "_internal/lib.bin"]


def test_zips_are_deterministic(built, repo, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    run(built, repo, a)
    run(built, repo, b)
    for z in a.glob("*.zip"):
        assert z.read_bytes() == (b / z.name).read_bytes()
    assert (a / "manifest.json").read_bytes() == (b / "manifest.json").read_bytes()


@pytest.mark.parametrize("victim,message", [
    ("ratex-dll", "equations"), ("webhost-exe", "host"), ("webui-dist", "web"), ("app", "core"),
    ("updater", "updater"), ("installer", "installer"),
])
def test_missing_input_fails_clearly(built, repo, tmp_path, victim, message):
    import shutil
    shutil.rmtree(built / victim)
    with pytest.raises(mr.ReleaseError, match=message):
        run(built, repo, tmp_path / "out")


def test_incomplete_folder_fails(built, repo, tmp_path):
    (built / "app" / "QuickNotes.exe").unlink()
    with pytest.raises(mr.ReleaseError, match="QuickNotes.exe"):
        run(built, repo, tmp_path / "out")


def _hashes(built, repo, tmp_path, name):
    m = run(built, repo, tmp_path / name)
    return {c["id"]: c["inputsHash"] for c in m["packs"]}


def test_inputs_hash_stable_and_scoped(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    assert before == _hashes(built, repo, tmp_path, "o2")
    (repo / "webui" / "index.html").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "web change")
    after = _hashes(built, repo, tmp_path, "o3")
    assert after["web"] != before["web"]
    assert {k: v for k, v in after.items() if k != "web"} == {k: v for k, v in before.items() if k != "web"}


def test_inputs_hash_ignores_working_tree_line_endings(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    f = repo / "native" / "webhost" / "p.cs"
    f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))  # working tree only; the index is unchanged
    assert _hashes(built, repo, tmp_path, "o2") == before


def test_inputs_hash_fails_without_tracked_files(built, repo, tmp_path):
    _git(repo, "rm", "-rq", "setup")
    _git(repo, "commit", "-qm", "rm")
    with pytest.raises(mr.ReleaseError, match="updater"):
        run(built, repo, tmp_path / "out")


def test_inputs_hash_fails_outside_a_git_repo(built, tmp_path):
    with pytest.raises(mr.ReleaseError):
        run(built, tmp_path / "not-a-repo-dir-that-exists-nowhere", tmp_path / "out")


def test_symlinks_are_refused(built, repo, tmp_path):
    (built / "webui-dist" / "link").symlink_to(built / "app" / "QuickNotes.exe")
    with pytest.raises(mr.ReleaseError, match="symlink"):
        run(built, repo, tmp_path / "out")


# -- marker / prune -----------------------------------------------------------------------------------

def test_marker_round_trip(built, repo, tmp_path):
    out = tmp_path / "out"
    run(built, repo, out)
    first = (out / "release-notes.md").read_text(encoding="utf-8").splitlines()[0]
    assert mr.parse_marker(first + "\nrest") == {"format": 1, "branch": "main", "build": 42, "commit": "c" * 40}


@pytest.mark.parametrize("body", [None, "", "hello", "<!-- quicknotes-release: {bad} -->",
                                  '<!-- quicknotes-release: {"branch":"m","build":true} -->',
                                  '<!-- quicknotes-release: {"branch":"m","build":"3"} -->',
                                  ' text\n<!-- quicknotes-release: {"branch":"m","build":3} -->'])
def test_unparsable_markers_are_not_managed(body):
    assert mr.parse_marker(body) is None


def rel(tag, branch, build):
    return {"tag_name": tag, "body": mr.marker_line(branch, build, "x")}


def test_prune_keeps_newest_per_branch():
    rels = [rel(f"build-main-{i}", "main", i) for i in (1, 2, 3, 4)] + [rel("build-ui-1", "ui", 1)]
    assert sorted(mr.select_prunable(rels, 2)) == ["build-main-1", "build-main-2"]


def test_prune_never_touches_unmanaged():
    rels = [{"tag_name": "prebuilt-main", "body": "Built from abc"}, {"tag_name": "v1", "body": None},
            rel("build-main-1", "main", 1)]
    assert mr.select_prunable(rels, 0) == ["build-main-1"]


def test_prune_removes_deleted_branches():
    rels = [rel("build-gone-9", "gone", 9), rel("build-main-1", "main", 1)]
    assert mr.select_prunable(rels, 5, ["main"]) == ["build-gone-9"]
    assert mr.select_prunable(rels, 5) == []


def test_prune_handles_concatenated_pages_and_empty_input():
    page1 = json.dumps([rel("build-main-1", "main", 1)])
    page2 = json.dumps([rel("build-main-2", "main", 2)])
    assert mr.parse_pages(page1 + "\n" + page2 + "\n") == json.loads(page1) + json.loads(page2)
    assert mr.parse_pages("") == [] and mr.parse_pages(" \n ") == []
    assert mr.select_prunable(mr.parse_pages(page1 + page2), 1) == ["build-main-1"]


def test_cli_prune_reads_stdin(monkeypatch, capsys):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([rel("build-main-1", "main", 1), rel("build-main-2", "main", 2)])))
    assert mr.main(["prune", "--keep", "1"]) == 0
    assert capsys.readouterr().out.split() == ["build-main-1"]


# -- the sample the C# reader is tested against ------------------------------------------------------------

SAMPLE = Path(__file__).resolve().parent.parent / "setup" / "tests" / "Setup.Tests" / "Fixtures" / "manifest.sample.json"


def test_committed_manifest_sample_is_what_the_generator_writes(built, repo, tmp_path):
    """setup/ parses this exact file in its tests, so a change to the manifest format fails here until the sample is
    regenerated (QN_UPDATE_FIXTURES=1 pytest tests/test_make_release.py) and then fails the C# tests if they disagree."""
    import os
    out = tmp_path / "out"
    run(built, repo, out)
    generated = (out / "manifest.json").read_bytes()
    if os.environ.get("QN_UPDATE_FIXTURES"):
        SAMPLE.write_bytes(generated)

    def shape(raw):
        data = json.loads(raw)
        for pack in data["packs"]:
            # zip size and hash depend on the zlib build, which differs between machines; the deterministic-zip
            # test covers them on one machine
            pack.pop("size"), pack.pop("sha256")
        return data

    assert shape(SAMPLE.read_bytes()) == shape(generated)
