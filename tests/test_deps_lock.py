"""dev_tools/deps_lock.py and build_layout.py: which third-party files are installed, and that the result is complete."""
import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dev_tools"))
import build_layout  # noqa: E402
import deps_lock  # noqa: E402


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


PYTHON_ZIP = make_zip({"python312.dll": "dll", "python312.zip": "stdlib", "python312._pth": "x", "python.exe": "e",
                       "pythonw.exe": "w", "_ssl.pyd": "ssl", "LICENSE.txt": "l"})
QT_WHEEL = make_zip({"PySide6/__init__.py": "init", "PySide6/QtCore.pyd": "core", "PySide6/QtNetwork.pyd": "net",
                     "PySide6/Qt6Core.dll": "q6", "PySide6/Qt6Pdf.dll": "pdf", "PySide6/scripts/deploy.py": "d",
                     "PySide6/QtCore.pyi": "stub", "PySide6/plugins/platforms/qwindows.dll": "win",
                     "PySide6-6.11.2.dist-info/METADATA": "m"})
SHIBOKEN_WHEEL = make_zip({"shiboken6/__init__.py": "i", "shiboken6/Shiboken.pyd": "s"})
TYPST_WHEEL = make_zip({"typst/__init__.py": "i", "typst/_typst.pyd": "t", "typst-0.15.2.dist-info/METADATA": "m"})
WHEELS = {"PySide6-Essentials": QT_WHEEL, "shiboken6": SHIBOKEN_WHEEL, "typst": TYPST_WHEEL}
URLS = {name: f"https://files.pythonhosted.org/{name}.whl" for name in WHEELS}
PY_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"

UPSTREAM = {"python": {"version": "3.12.10", "url": PY_URL},
            "wheels": [{"pack": "pyside6", "project": "PySide6-Essentials", "title": "Qt"},
                       {"pack": "shiboken6", "project": "shiboken6", "title": "Bindings"},
                       {"pack": "typst", "project": "typst", "title": "Typst"}]}
CONSTRAINTS = "PySide6-Essentials==6.11.2\nshiboken6==6.11.2  # pinned\ntyped==1\ntypst==0.15.2\n"


def fetch_json(url):
    name = url.split("/pypi/")[1].split("/")[0]
    data = WHEELS[name]
    return {"urls": [{"filename": f"{name}-1-cp39-abi3-win_amd64.whl", "packagetype": "bdist_wheel", "url": URLS[name],
                      "size": len(data), "digests": {"sha256": hashlib.sha256(data).hexdigest()}}]}


def fetch_bytes(url):
    if url == PY_URL:
        return PYTHON_ZIP
    return next(WHEELS[n] for n in WHEELS if URLS[n] == url)


@pytest.fixture
def frozen(tmp_path):
    """What PyInstaller collected: the modules the app imports, not QtNetwork or Pdf."""
    root = tmp_path / "dist" / "QuickNotes" / "_internal"
    for rel in ("PySide6/QtCore.pyd", "PySide6/Qt6Core.dll", "PySide6/plugins/platforms/qwindows.dll",
                "shiboken6/Shiboken.pyd", "typst/_typst.pyd", "python312.dll", "base_library.zip"):
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
    return tmp_path / "dist" / "QuickNotes"


def lock_for(frozen):
    return deps_lock.build_lock(frozen, CONSTRAINTS, UPSTREAM, fetch_json, fetch_bytes)


def test_constraints_parsing_handles_comments_names_and_garbage():
    pins = deps_lock.parse_constraints(CONSTRAINTS + "\n# comment\n-e .\nfoo>=1\n")
    assert pins["pyside6-essentials"] == "6.11.2" and pins["shiboken6"] == "6.11.2" and pins["typst"] == "0.15.2"
    assert "foo" not in pins


def test_only_what_the_app_uses_is_kept(frozen):
    lock = lock_for(frozen)
    by = {p["id"]: p for p in lock["packs"]}
    assert set(by["pyside6"]["keep"]) == {"PySide6/QtCore.pyd", "PySide6/Qt6Core.dll", "PySide6/__init__.py",
                                          "PySide6/plugins/platforms/qwindows.dll"}
    assert "PySide6/QtNetwork.pyd" not in by["pyside6"]["keep"]         # never imported: not downloaded
    assert not any(k.endswith((".pyi", "METADATA")) or "/scripts/" in k for k in by["pyside6"]["keep"])
    assert set(by["typst"]["keep"]) == {"typst/__init__.py", "typst/_typst.pyd"}
    assert by["pyside6"]["installTo"] == "app/site-packages" and by["python"]["installTo"] == "app"
    assert by["pyside6"]["installedSize"] < sum(len(v) for v in [QT_WHEEL])      # smaller than the wheel's own contents
    assert lock["pythonDll"] == "python312.dll" and lock["unmatched"] == {}


def test_python_runtime_skips_exes_and_the_pth_file(frozen):
    keep = {p["id"]: p for p in lock_for(frozen)["packs"]}["python"]["keep"]
    assert "python312.dll" in keep and "_ssl.pyd" in keep and "python312.zip" in keep
    assert not any(k in keep for k in ("python.exe", "pythonw.exe", "python312._pth"))


def test_content_id_changes_with_the_download_or_the_files(frozen):
    a = {p["id"]: p["contentId"] for p in lock_for(frozen)["packs"]}
    assert a == {p["id"]: p["contentId"] for p in lock_for(frozen)["packs"]}
    (frozen / "_internal" / "PySide6" / "QtNetwork.pyd").write_bytes(b"x")      # the app now uses QtNetwork
    b = {p["id"]: p["contentId"] for p in lock_for(frozen)["packs"]}
    assert {k for k in a if a[k] != b[k]} == {"pyside6"}


def test_a_download_that_does_not_match_pypis_digest_is_refused(frozen):
    def tampered(url):
        data = fetch_bytes(url)
        return data + b"\0" if url == URLS["typst"] else data
    with pytest.raises(deps_lock.LockError, match="digest"):
        deps_lock.build_lock(frozen, CONSTRAINTS, UPSTREAM, fetch_json, tampered)


def test_an_unpinned_dependency_is_refused(frozen):
    with pytest.raises(deps_lock.LockError, match="not pinned"):
        deps_lock.build_lock(frozen, "typst==0.15.2\n", UPSTREAM, fetch_json, fetch_bytes)


def test_files_pyinstaller_collected_but_the_wheel_lacks_are_reported(frozen):
    (frozen / "_internal" / "PySide6" / "generated.dll").write_bytes(b"x")
    assert deps_lock.build_lock(frozen, CONSTRAINTS, UPSTREAM, fetch_json, fetch_bytes)["unmatched"] == {
        "pyside6": ["PySide6/generated.dll"]}


@pytest.mark.parametrize("name,ok", [("PySide6/a.pyd", True), ("a/../b", False), ("/abs", False), ("a:b", False),
                                     ("dir/NUL.txt", False), ("dir/x.", False), ("dir/x ", False), ("", False)])
def test_safe_member_matches_the_installers_rules(name, ok):
    assert deps_lock.safe_member(name) is ok


def test_pick_wheel_prefers_abi3_win64_and_never_free_threaded():
    files = [{"filename": "x-1-cp313-cp313t-win_amd64.whl", "packagetype": "bdist_wheel", "url": "u1", "size": 1, "digests": {"sha256": "a"}},
             {"filename": "x-1-cp312-cp312-win_amd64.whl", "packagetype": "bdist_wheel", "url": "u2", "size": 1, "digests": {"sha256": "b"}},
             {"filename": "x-1-cp39-abi3-win_amd64.whl", "packagetype": "bdist_wheel", "url": "u3", "size": 1, "digests": {"sha256": "c"}},
             {"filename": "x-1-cp39-abi3-win_arm64.whl", "packagetype": "bdist_wheel", "url": "u4", "size": 1, "digests": {"sha256": "d"}}]
    assert deps_lock.pick_wheel(files, "x", "1")["url"] == "u3"
    with pytest.raises(deps_lock.LockError):
        deps_lock.pick_wheel(files[:1] + files[3:], "x", "1")


# -- build_layout: the lock plus the sources give a complete installed folder ---------------------------------

def test_layout_is_assembled_from_the_lock_and_only_listed_files(frozen, tmp_path):
    lock = lock_for(frozen)
    lock_file = tmp_path / "deps.lock.json"
    lock_file.write_text(json.dumps(lock))
    cache = tmp_path / "cache"
    cache.mkdir()
    for p in lock["packs"]:                                  # same cache naming as deps_lock.py, so no network
        (cache / hashlib.sha256(p["url"].encode()).hexdigest()).write_bytes(fetch_bytes(p["url"]))
    repo = tmp_path / "repo"
    for rel in ("main.py", "app/a.py", "utils/u.py", "resources/icons/i.svg", "app/tests/t.py"):
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True, capture_output=True)
    launcher = tmp_path / "launcher" / "QuickNotes.exe"
    launcher.parent.mkdir()
    launcher.write_bytes(b"exe")
    out = tmp_path / "layout"
    build_layout.build(lock_file, launcher, out, repo, cache, None)
    app = out / "app"
    assert (app / "QuickNotes.exe").read_bytes() == b"exe"
    assert (app / "python312._pth").read_text().splitlines() == ["python312.zip", ".", "site-packages", "src"]
    assert (app / "python312.dll").is_file() and not (app / "python.exe").exists()
    assert (app / "site-packages" / "PySide6" / "QtCore.pyd").is_file()
    assert not (app / "site-packages" / "PySide6" / "QtNetwork.pyd").exists()
    assert (app / "site-packages" / "typst" / "_typst.pyd").is_file()
    assert (app / "src" / "main.py").is_file() and (app / "src" / "resources" / "icons" / "i.svg").is_file()
    assert not (app / "src" / "app" / "tests").exists()


def test_layout_refuses_a_download_that_differs_from_the_lock(frozen, tmp_path):
    lock = lock_for(frozen)
    pack = lock["packs"][3]
    with pytest.raises(build_layout.mr.ReleaseError, match="does not match"):
        build_layout.install_upstream(pack, fetch_bytes(pack["url"]) + b"x", tmp_path)
    stale = dict(pack, keep=pack["keep"] + ["typst/gone.pyd"], size=len(TYPST_WHEEL), sha256=hashlib.sha256(TYPST_WHEEL).hexdigest())
    with pytest.raises(build_layout.mr.ReleaseError, match="not in the download"):
        build_layout.install_upstream(stale, TYPST_WHEEL, tmp_path)
