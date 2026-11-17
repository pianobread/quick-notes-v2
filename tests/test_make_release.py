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


REPO_FILES = ("main.py", "app/a.py", "ui/u.py", "storage/s.py", "equations/e.py", "models/m.py",
              "pdfexport/p.py", "shortcuts/s.py", "utils/u.py", "webhost/w.py", "requirements.txt",
              "packaging/QuickNotes.spec", "packaging/ml-requirements.txt", "classify/c.py",
              "dev_tools/classifier/model-sources.json", "dev_tools/classifier/b.py", "dev_tools/classifier_bench/data/notes.txt", "resources/icons/i.svg", "native/ratex_bridge/lib.rs",
              "native/ratex_bridge/tests/t.rs", "native/webhost/p.cs", "native/webhost/tests/t.cs",
              "webui/index.html", "webui/test/t.js", "setup/src/Updater/u.cs", "setup/src/Setup.Core/c.cs",
              "setup/src/Shared/s.cs", "setup/Directory.Build.props", "setup/tests/Setup.Tests/Fixtures/x.json",
              "tests/test_x.py", "dev_tools/d.py", "dev_tools/check_dll_exports.py", "dev_tools/make_release.py",
              ".github/workflows/build.yml", "docs/a.md")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    for rel in REPO_FILES:
        f = r / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{rel}\n", encoding="utf-8")
    _git(r, "init", "-q")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


BUILT_FILES = {
    "ratex-dll/quick_notes_ratex_bridge.dll": b"dll",
    "webhost/QuickNotes.WebHost.exe": b"host",
    "webhost/QuickNotes.WebHost.dll": b"hostdll",
    "webhost/QuickNotes.WebHost.deps.json": b"{}",
    "webhost/System.Private.CoreLib.dll": b"corelib",
    "webhost/Microsoft.Web.WebView2.Core.dll": b"wv2",
    "webhost/QuickNotes.WebHost.pdb": b"pdb",
    "webui-dist/index.html": b"<html>",
    "webui-dist/assets/x.js": b"js",
    "app/QuickNotes.exe": b"exe",
    "app/_internal/python312.dll": b"py",
    "app/_internal/PySide6/QtCore.pyd": b"qt",
    "app/_internal/shiboken6/s.pyd": b"sh",
    "app/_internal/typst/typst.pyd": b"typst",
    "app/_internal/resources/icons/i.svg": b"icon",
    "app/_internal/build_info.json": b"{\"number\": 0}",
    "ml-site/ml.json": b"{}",
    "ml-site/numpy/__init__.py": b"np",
    "model-folder/manifest.json": b"{}",
    "model-folder/span_head.npz": b"head",
    "model-folder/model_quantized.onnx": b"onnx",
    "model-folder/tokenizer.json": b"tok",
    "updater/QuickNotesUpdater.exe": b"upd",
    "installer/QuickNotesSetup.exe": b"setup",
    "installer/installer.config.json": b'{"repository": "o/r"}',
}
PACK_IDS = ["app", "stamp", "runtime", "qt", "typst", "equations", "host", "host-runtime", "web", "ml", "model", "updater"]


def _write_built(b, files):
    for rel, data in files.items():
        f = b / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return b


@pytest.fixture
def built(tmp_path):
    return _write_built(tmp_path / "built", BUILT_FILES)


def run(built, repo, out, build=42, reuse=None):
    return mr.assemble(built, out, "o/r", "main", build, "c" * 40, "2026-11-10T19:00:00Z", repo, reuse)


def names(out, pack, build=42):
    return sorted(zipfile.ZipFile(out / f"{pack}-{build}.zip").namelist())


def test_manifest_shape_and_values(built, repo, tmp_path):
    out = tmp_path / "out"
    m = run(built, repo, out)
    on_disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk == m
    assert list(on_disk) == ["format", "repository", "branch", "build", "commit", "builtAt", "label",
                             "groups", "packs", "requirements", "units"]
    assert on_disk["build"] == 42 and on_disk["label"] == "main build 42"
    assert [c["id"] for c in on_disk["packs"]] == PACK_IDS
    assert set(on_disk["units"]) == set(mr.UNITS)
    for c in on_disk["packs"]:
        z = out / c["file"]
        assert c["file"] == f"{c['id']}-42.zip"
        assert c["size"] == z.stat().st_size
        assert c["sha256"] == hashlib.sha256(z.read_bytes()).hexdigest()
        assert c["installedSize"] == sum(i.file_size for i in zipfile.ZipFile(z).infolist())
        assert len(c["inputsHash"]) == 64
    by = {c["id"]: c for c in on_disk["packs"]}
    assert "group" not in by["app"] and by["host"]["group"] == "editors" and by["host-runtime"]["group"] == "editors"
    assert by["host"]["required"] is False and by["app"]["required"] is True
    assert {by[p]["mode"] for p in by if p not in ("web", "ml", "model")} == {"files"} and by["web"]["mode"] == "folder"
    assert by["ml"]["mode"] == "folder" and by["ml"]["installTo"] == "resources/ml"
    assert by["ml"]["required"] is False and by["ml"]["group"] == "training"
    # the model replaces the app's bundled model folder as a whole, and travels with the libraries it needs
    assert by["model"]["mode"] == "folder" and by["model"]["installTo"] == "resources/models/note-classifier"
    assert by["model"]["required"] is False and by["model"]["group"] == "training"
    assert on_disk["groups"]["training"]["default"] is False
    assert (out / "tag.txt").read_text() == "build-main-42"
    assert (out / "QuickNotesSetup.exe").read_bytes() == b"setup"
    assert (out / "installer.config.json").read_bytes() == b'{"repository": "o/r"}'
    assert b"\r" not in (out / "manifest.json").read_bytes()


def test_the_build_output_is_split_by_how_often_it_changes(built, repo, tmp_path):
    out = tmp_path / "out"
    run(built, repo, out)
    assert names(out, "app") == ["QuickNotes.exe", "_internal/resources/icons/i.svg"]
    assert names(out, "runtime") == ["_internal/python312.dll"]
    assert names(out, "qt") == ["_internal/PySide6/QtCore.pyd", "_internal/shiboken6/s.pyd"]
    assert names(out, "typst") == ["_internal/typst/typst.pyd"]
    assert names(out, "stamp") == ["build_info.json"]
    assert names(out, "host") == ["QuickNotes.WebHost.deps.json", "QuickNotes.WebHost.dll", "QuickNotes.WebHost.exe"]
    assert names(out, "host-runtime") == ["Microsoft.Web.WebView2.Core.dll", "System.Private.CoreLib.dll"]
    assert names(out, "web") == ["assets/x.js", "index.html"]
    stamp = json.loads(zipfile.ZipFile(out / "stamp-42.zip").read("build_info.json"))
    assert stamp["number"] == 42 and stamp["branch"] == "main"


def test_every_built_file_lands_in_exactly_one_pack_except_the_dropped_ones(built, repo, tmp_path):
    out = tmp_path / "out"
    run(built, repo, out)
    seen = []
    for pack in ("app", "runtime", "qt", "typst"):
        seen += names(out, pack)
    assert len(seen) == len(set(seen))
    assert "_internal/build_info.json" not in seen   # replaced by the stamp pack
    assert not any(n.endswith(".pdb") for p in ("host", "host-runtime") for n in names(out, p))


def test_zips_are_deterministic(built, repo, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    run(built, repo, a)
    run(built, repo, b)
    for z in a.glob("*.zip"):
        assert z.read_bytes() == (b / z.name).read_bytes()
    assert (a / "manifest.json").read_bytes() == (b / "manifest.json").read_bytes()


def _base_library(order):
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in order:
            z.writestr(zipfile.ZipInfo(n, (2026, 1, 1 + len(n), 0, 0, 0)), n.encode())
    return buf.getvalue()


def _hashes(built, repo, tmp_path, name):
    m = run(built, repo, tmp_path / name)
    return {c["id"]: c["inputsHash"] for c in m["packs"]}


def test_base_library_zip_entry_order_does_not_change_the_runtime_pack(built, repo, tmp_path):
    (built / "app/_internal/base_library.zip").write_bytes(_base_library(["a.pyc", "b.pyc", "c.pyc"]))
    before = _hashes(built, repo, tmp_path, "o1")
    (built / "app/_internal/base_library.zip").write_bytes(_base_library(["c.pyc", "a.pyc", "b.pyc"]))
    assert _hashes(built, repo, tmp_path, "o2") == before


def test_a_python_change_moves_the_app_pack_only(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    (repo / "app/a.py").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "py change")
    (built / "app/QuickNotes.exe").write_bytes(b"exe2")   # what the rebuild would produce
    after = _hashes(built, repo, tmp_path, "o2")
    assert after["app"] != before["app"]
    assert {k: v for k, v in after.items() if k != "app"} == {k: v for k, v in before.items() if k != "app"}


def test_the_stamp_pack_is_the_only_thing_that_differs_between_builds_of_the_same_code(built, repo, tmp_path):
    a = _hashes(built, repo, tmp_path, "o1")
    m = run(built, repo, tmp_path / "o2", build=43)
    b = {c["id"]: c["inputsHash"] for c in m["packs"]}
    assert {k for k in a if a[k] != b[k]} == {"stamp"}


def test_a_library_change_moves_the_library_and_the_app_pack_that_depends_on_it(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    (built / "app/_internal/python312.dll").write_bytes(b"py2")
    after = _hashes(built, repo, tmp_path, "o2")
    assert {k for k in before if before[k] != after[k]} == {"runtime", "app"}


def test_host_runtime_change_moves_host_too(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    (built / "webhost/System.Private.CoreLib.dll").write_bytes(b"corelib2")
    after = _hashes(built, repo, tmp_path, "o2")
    assert {k for k in before if before[k] != after[k]} == {"host-runtime", "host"}


def test_documentation_and_tests_do_not_move_pack_hashes(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    for rel in ("docs/a.md", "tests/test_x.py", "native/webhost/tests/t.cs", "webui/test/t.js",
                "native/ratex_bridge/tests/t.rs", "setup/tests/Setup.Tests/Fixtures/x.json"):
        (repo / rel).write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "non-shipping")
    assert _hashes(built, repo, tmp_path, "o2") == before


def test_inputs_hash_stable_and_scoped(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    assert before == _hashes(built, repo, tmp_path, "o2")
    (repo / "webui" / "index.html").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "web change")
    after = _hashes(built, repo, tmp_path, "o3")
    assert after["web"] != before["web"]
    assert {k: v for k, v in after.items() if k != "web"} == {k: v for k, v in before.items() if k != "web"}


def test_the_model_pack_hash_follows_its_own_inputs_only(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    (repo / "dev_tools/classifier/model-sources.json").write_text("{}\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "pin")
    after = _hashes(built, repo, tmp_path, "o2")
    assert {k for k in before if before[k] != after[k]} == {"model"}
    # a change to the classifier changes what the head was trained for, and the app that loads it
    (repo / "classify/c.py").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "classify")
    third = _hashes(built, repo, tmp_path, "o3")
    assert {k for k in after if after[k] != third[k]} == {"app", "model"}


def test_inputs_hash_ignores_working_tree_line_endings(built, repo, tmp_path):
    before = _hashes(built, repo, tmp_path, "o1")
    f = repo / "native" / "webhost" / "p.cs"
    f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))  # working tree only; the index is unchanged
    assert _hashes(built, repo, tmp_path, "o2") == before


def test_inputs_hash_fails_without_tracked_files(built, repo, tmp_path):
    _git(repo, "rm", "-rq", "setup")
    _git(repo, "commit", "-qm", "rm")
    with pytest.raises(mr.ReleaseError, match="setup"):
        run(built, repo, tmp_path / "out")


def test_inputs_hash_fails_outside_a_git_repo(built, tmp_path):
    with pytest.raises(mr.ReleaseError):
        run(built, tmp_path / "not-a-repo-dir-that-exists-nowhere", tmp_path / "out")


def test_symlinks_are_refused(built, repo, tmp_path):
    (built / "webui-dist" / "link").symlink_to(built / "app" / "QuickNotes.exe")
    with pytest.raises(mr.ReleaseError, match="symlink"):
        run(built, repo, tmp_path / "out")


@pytest.mark.parametrize("victim,message", [
    ("webui-dist", "web"), ("webhost", "host"), ("ratex-dll", "ratex"), ("app", "app"), ("updater", "setup"),
])
def test_a_unit_that_is_neither_built_nor_reusable_fails_clearly(built, repo, tmp_path, victim, message):
    import shutil
    shutil.rmtree(built / victim)
    with pytest.raises(mr.ReleaseError, match=message):
        run(built, repo, tmp_path / "out")


def test_incomplete_app_build_fails(built, repo, tmp_path):
    (built / "app" / "QuickNotes.exe").unlink()
    with pytest.raises(mr.ReleaseError, match="QuickNotes.exe|app"):
        run(built, repo, tmp_path / "out")


def test_a_unit_with_only_some_of_its_artifacts_fails(built, repo, tmp_path):
    import shutil
    shutil.rmtree(built / "installer")
    with pytest.raises(mr.ReleaseError, match="incomplete"):
        run(built, repo, tmp_path / "out")


# -- reuse and plan ----------------------------------------------------------------------------------------

def test_unbuilt_units_are_copied_from_the_release_they_were_built_in(built, repo, tmp_path):
    import shutil
    old = tmp_path / "old"
    old_manifest = run(built, repo, old, build=10)
    reuse = tmp_path / "reuse"
    for unit in mr.ARTIFACTS:
        shutil.copytree(old, reuse / unit)
    # a new build with only the web part rebuilt
    only_web = _write_built(tmp_path / "only-web", {"webui-dist/index.html": b"<html>new"})
    out = tmp_path / "out"
    m = run(only_web, repo, out, build=11, reuse=reuse)
    by = {c["id"]: c for c in m["packs"]}
    old_by = {c["id"]: c for c in old_manifest["packs"]}
    assert by["web"]["file"] == "web-11.zip" and by["web"]["sha256"] != old_by["web"]["sha256"]
    for pid in ("app", "runtime", "qt", "typst", "host", "host-runtime", "equations", "updater"):
        assert by[pid]["file"] == old_by[pid]["file"] == f"{pid}-10.zip"
        assert by[pid]["sha256"] == old_by[pid]["sha256"] and by[pid]["inputsHash"] == old_by[pid]["inputsHash"]
        assert (out / by[pid]["file"]).read_bytes() == (old / by[pid]["file"]).read_bytes()
    assert by["stamp"]["file"] == "stamp-11.zip"
    assert (out / "QuickNotesSetup.exe").read_bytes() == b"setup"


def test_a_reused_pack_that_does_not_match_its_recorded_checksum_is_refused(built, repo, tmp_path):
    import shutil
    old = tmp_path / "old"
    run(built, repo, old, build=10)
    reuse = tmp_path / "reuse"
    for unit in mr.ARTIFACTS:
        shutil.copytree(old, reuse / unit)
    (reuse / "app" / "qt-10.zip").write_bytes(b"tampered")
    only_web = _write_built(tmp_path / "only-web", {"webui-dist/index.html": b"<html>new"})
    with pytest.raises(mr.ReleaseError, match="checksum"):
        run(only_web, repo, tmp_path / "out", build=11, reuse=reuse)


def _manifest(repo, branch="main", build=10):
    return {"branch": branch, "build": build, "units": {u: mr.unit_key(u, repo) for u in mr.UNITS},
            "packs": [{"id": p, "file": f"{p}-{build}.zip"} for p in PACK_IDS]}


def test_plan_builds_everything_when_nothing_was_built_before(repo):
    p = mr.plan([], "main", repo)
    assert all(v["build"] for v in p["units"].values()) and p["publish"] is True and p["baseline"] is None


def test_plan_builds_nothing_when_the_head_was_already_built(repo):
    p = mr.plan([_manifest(repo)], "main", repo)
    assert not any(v["build"] for v in p["units"].values())
    assert p["publish"] is False and p["baseline"] == "build-main-10"
    assert p["units"]["web"]["reuse"] == "build-main-10" and p["units"]["web"]["files"] == ["web-10.zip"]
    assert p["units"]["setup"]["files"] == ["updater-10.zip", "QuickNotesSetup.exe", "installer.config.json"]


def test_plan_rebuilds_only_the_units_whose_inputs_changed(repo):
    old = _manifest(repo)
    (repo / "webui/index.html").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "web")
    p = mr.plan([old], "main", repo)
    assert [u for u, v in p["units"].items() if v["build"]] == ["web"]
    assert p["publish"] is True


def test_a_classify_change_rebuilds_the_app_the_model_and_the_tests(repo):
    """classify/ is imported by the app and decides what the model's head is built for: leaving it out of the inputs
    meant a classifier-only push built nothing and ran no tests."""
    old = _manifest(repo)
    (repo / "classify/c.py").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "classify")
    p = mr.plan([old], "main", repo)
    assert {u for u, v in p["units"].items() if v["build"]} == {"app", "model", "pytests"}


def test_changing_a_model_pin_rebuilds_only_the_model_and_the_tests(repo):
    old = _manifest(repo)
    (repo / "dev_tools/classifier/model-sources.json").write_text("{}\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "pin")
    p = mr.plan([old], "main", repo)
    assert {u for u, v in p["units"].items() if v["build"]} == {"model", "pytests"}
    assert p["units"]["model"]["files"] == [] and p["units"]["app"]["reuse"] == "build-main-10"


def test_a_model_pack_that_was_not_rebuilt_is_reused_from_the_release_that_has_it(repo):
    p = mr.plan([_manifest(repo)], "main", repo)
    assert p["units"]["model"] == {"build": False, "reuse": "build-main-10", "files": ["model-10.zip"]}


def test_a_markdown_only_change_builds_and_publishes_nothing(repo):
    old = _manifest(repo)
    (repo / "docs/a.md").write_text("more words\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "docs")
    p = mr.plan([old], "main", repo)
    assert not any(v["build"] for v in p["units"].values()) and p["publish"] is False


def test_a_test_only_change_runs_the_tests_but_builds_no_packs(repo):
    old = _manifest(repo)
    (repo / "tests/test_x.py").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "test")
    p = mr.plan([old], "main", repo)
    assert [u for u, v in p["units"].items() if v["build"]] == ["pytests"]


def test_a_tooling_change_rebuilds_every_unit(repo):
    old = _manifest(repo)
    (repo / ".github/workflows/build.yml").write_text("changed\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "ci")
    assert all(v["build"] for v in mr.plan([old], "main", repo)["units"].values())


def test_a_new_branch_reuses_what_another_branch_already_built(repo):
    p = mr.plan([_manifest(repo, "main", 10)], "feature", repo)
    assert not any(v["build"] for v in p["units"].values())
    assert p["units"]["app"]["reuse"] == "build-main-10"
    assert p["publish"] is True and p["baseline"] is None    # a branch with no release of its own gets one


def test_plan_prefers_this_branchs_own_builds_and_ignores_manifests_without_units(repo):
    mine, other = _manifest(repo, "feature", 3), _manifest(repo, "main", 99)
    legacy = {"branch": "main", "build": 120, "packs": []}
    p = mr.plan([other, legacy, mine], "feature", repo)
    assert p["units"]["web"]["reuse"] == "build-feature-3"


def test_a_toolchain_change_changes_the_unit_key(repo, monkeypatch):
    before = mr.unit_key("app", repo)
    monkeypatch.setitem(mr.UNITS, "app", {**mr.UNITS["app"], "toolchain": "python-3.13"})
    assert mr.unit_key("app", repo) != before


def test_candidates_lists_this_branch_first_then_the_newest_others():
    rels = [rel("build-main-5", "main", 5), rel("build-ui-9", "ui", 9), rel("build-main-6", "main", 6),
            {"tag_name": "prebuilt-main", "body": "x"}, {**rel("build-main-7", "main", 7), "draft": True}]
    assert mr.candidates(rels, "main") == ["build-main-6", "build-main-5", "build-ui-9"]
    assert mr.candidates(rels, "ui", limit=2) == ["build-ui-9", "build-main-6"]


def test_cli_plan_writes_the_plan_and_github_outputs(repo, tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "a.json").write_text(json.dumps(_manifest(repo)), encoding="utf-8")
    gh = tmp_path / "gh.txt"
    assert mr.main(["plan", "--branch", "main", "--manifests", str(tmp_path / "m"), "--out", str(tmp_path / "p.json"),
                    "--repo-root", str(repo), "--github-output", str(gh)]) == 0
    text = gh.read_text()
    assert "build_web=false" in text and "publish=false" in text
    assert json.loads((tmp_path / "p.json").read_text())["baseline"] == "build-main-10"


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
