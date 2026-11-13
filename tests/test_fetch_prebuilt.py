import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dev_tools"))
import fetch_prebuilt as fp  # noqa: E402
import make_release as mr  # noqa: E402


def _release(branch, build):
    return {"tag_name": f"build-{branch}-{build}", "body": mr.marker_line(branch, build, "x")}


def test_newest_tag_picks_the_highest_build_of_the_branch_and_skips_unmanaged():
    rels = [_release("main", 3), _release("main", 11), _release("ui", 40), {"tag_name": "prebuilt-main", "body": "x"},
            {**_release("main", 99), "draft": True}]
    assert fp.newest_tag(rels, "main") == "build-main-11"
    assert fp.newest_tag(rels, "nope") is None


def _packs(tmp_path):
    files = {
        "equations": ("resources/native", "files", {"quick_notes_ratex_bridge.dll": b"dll"}),
        "host": ("resources/native/webhost", "files", {"QuickNotes.WebHost.exe": b"exe"}),
        "host-runtime": ("resources/native/webhost", "files", {"core.dll": b"core"}),
        "web": ("resources/web", "folder", {"index.html": b"<html>"}),
    }
    manifest, blobs = {"packs": []}, {}
    for pid, (to, mode, content) in files.items():
        z = tmp_path / f"{pid}-5.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for n, d in content.items():
                zf.writestr(n, d)
        blobs[z.name] = z
        manifest["packs"].append({"id": pid, "file": z.name, "installTo": to, "mode": mode,
                                  "sha256": hashlib.sha256(z.read_bytes()).hexdigest()})
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    blobs["manifest.json"] = tmp_path / "manifest.json"
    return blobs


def test_fetch_installs_the_split_host_and_replaces_the_web_folder(tmp_path):
    blobs = _packs(tmp_path / "remote") if (tmp_path / "remote").mkdir() is None else None
    res = tmp_path / "resources"
    (res / "web").mkdir(parents=True)
    (res / "web" / "stale.js").write_bytes(b"old")
    (res / "native").mkdir()
    (res / "native" / "QuickNotes.WebHost.exe").write_bytes(b"single-file")

    def download(repo, tag, name, folder):
        target = folder / name
        target.write_bytes(blobs[name].read_bytes())
        return target

    tag = fp.fetch("o/r", ["feature", "main"], res, lambda repo: [_release("main", 5)], download)
    assert tag == "build-main-5"
    assert (res / "native" / "webhost" / "QuickNotes.WebHost.exe").read_bytes() == b"exe"
    assert (res / "native" / "webhost" / "core.dll").read_bytes() == b"core"
    assert (res / "native" / "quick_notes_ratex_bridge.dll").read_bytes() == b"dll"
    assert (res / "web" / "index.html").exists() and not (res / "web" / "stale.js").exists()
    assert not (res / "native" / "QuickNotes.WebHost.exe").exists()


def test_fetch_refuses_a_corrupt_download(tmp_path):
    (tmp_path / "remote").mkdir()
    blobs = _packs(tmp_path / "remote")

    def download(repo, tag, name, folder):
        target = folder / name
        target.write_bytes(b"junk" if name == "web-5.zip" else blobs[name].read_bytes())
        return target

    import pytest
    with pytest.raises(ValueError, match="intact"):
        fp.fetch("o/r", ["main"], tmp_path / "res", lambda repo: [_release("main", 5)], download)
    assert not (tmp_path / "res").exists()    # nothing is installed unless every pack arrived intact


def test_fetch_reports_no_release(tmp_path):
    assert fp.fetch("o/r", ["main"], tmp_path, lambda repo: [], None) is None
