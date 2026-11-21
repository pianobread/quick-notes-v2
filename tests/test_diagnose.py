import json
import os
import subprocess
import sys
from pathlib import Path

from utils import diagnose

ROOT = Path(__file__).resolve().parent.parent


def test_diagnose_writes_the_documented_shape(tmp_path):
    out = tmp_path / "sub" / "d.json"
    diagnose.diagnose(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert set(data) == {"build", "frozen", "installed_layout", "imports", "executable", "python", "resources_dir", "found",
                         "activation_pipe"}
    assert data["installed_layout"] is False
    assert data["imports"] == {"PySide6.QtCore": True, "PySide6.QtGui": True, "PySide6.QtWidgets": True, "typst": True}
    assert set(data["found"]) == {"ratex_dll", "webhost_exe", "web_index"}
    assert all(isinstance(v, bool) for v in data["found"].values())
    assert data["frozen"] is False
    assert isinstance(data["build"]["number"], int)
    assert data["activation_pipe"].startswith("QuickNotes-")
    assert "\r" not in out.read_text(encoding="utf-8")


def test_found_flags_follow_the_resources_dir(tmp_path, monkeypatch):
    res = tmp_path / "res"
    (res / "native").mkdir(parents=True)
    (res / "web").mkdir()
    for rel in ("native/quick_notes_ratex_bridge.dll", "native/QuickNotes.WebHost.exe", "web/index.html"):
        (res / rel).write_bytes(b"x")
    monkeypatch.setenv("QUICKNOTES_RESOURCES_DIR", str(res))
    monkeypatch.delenv("QUICK_NOTES_RATEX_DLL", raising=False)
    monkeypatch.delenv("QUICK_NOTES_WEBHOST", raising=False)
    assert diagnose.collect()["found"] == {"ratex_dll": True, "webhost_exe": True, "web_index": True}
    (res / "web" / "index.html").unlink()
    assert diagnose.collect()["found"]["web_index"] is False


def test_cli_without_a_path_is_a_usage_error(capsys):
    assert diagnose.run_cli(["main.py", "--diagnose"]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_diagnose_in_a_real_process(tmp_path):
    out = tmp_path / "d.json"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QUICKNOTES_DATA_DIR": str(tmp_path / "data")}
    done = subprocess.run([sys.executable, str(ROOT / "main.py"), "--diagnose", str(out)],
                          env=env, capture_output=True, text=True, timeout=60, cwd=str(tmp_path))
    assert done.returncode == 0, done.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["build"]["number"] >= 0
    # it must not have started the app: no data folder was created by a profile lock
    assert not (tmp_path / "data" / "instance.lock").exists()
