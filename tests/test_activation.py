import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from PySide6.QtNetwork import QLocalSocket  # noqa: F401

from utils.activation import ActivationServer, activation_name, notify_running_instance


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_second_launch_brings_first_to_front(qapp):
    """A real second process asks the first (this one) to show itself."""
    import subprocess
    import sys
    from pathlib import Path

    shown = []
    server = ActivationServer("pytest-activation", lambda: shown.append(True))
    assert server.start()
    project = str(Path(__file__).resolve().parent.parent)
    code = (
        "import sys; sys.path.insert(0, %r);"
        "from PySide6.QtCore import QCoreApplication;"
        "from utils.activation import notify_running_instance;"
        "app = QCoreApplication([]);"
        "sys.exit(0 if notify_running_instance('pytest-activation', 5000) else 3)"
    ) % project
    child = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: loop.quit() if child.poll() is not None else None)
    timer.start()
    QTimer.singleShot(15000, loop.quit)
    loop.exec()
    timer.stop()
    server.stop()
    if child.poll() is None:
        child.kill()
    assert child.returncode == 0
    assert shown == [True]


def test_no_server_means_not_answered(qapp):
    assert notify_running_instance("pytest-nobody-home", timeout_ms=300) is False


def test_activation_name_is_per_profile():
    assert activation_name("prod") != activation_name("dev")


def test_running_instance_reports_its_build(qapp):
    """A real second process learns which build the first one is."""
    import json
    import subprocess
    import sys
    from pathlib import Path
    from utils import build_info

    server = ActivationServer("pytest-activation-info", lambda: None)
    assert server.start()
    project = str(Path(__file__).resolve().parent.parent)
    code = (
        "import sys, json; sys.path.insert(0, %r);"
        "from PySide6.QtCore import QCoreApplication;"
        "from utils.activation import ask_running_instance;"
        "app = QCoreApplication([]);"
        "print(json.dumps(ask_running_instance('pytest-activation-info', 5000)))"
    ) % project
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                             env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: loop.quit() if child.poll() is not None else None)
    timer.start()
    QTimer.singleShot(15000, loop.quit)
    loop.exec()
    timer.stop()
    server.stop()
    out = child.stdout.read()
    if child.poll() is None:
        child.kill()
    answered, info = json.loads(out.strip().splitlines()[-1])
    assert answered and info["number"] == build_info.BUILD_NUMBER


def test_mismatch_message():
    from utils import build_info
    ours = {"number": 6, "label": "update 6", "path": "D:/new/quick_notes"}
    assert build_info.mismatch_message({"number": 6, "label": "update 6", "path": "D:/new/quick_notes"}, ours) is None
    older = build_info.mismatch_message({"number": 5, "label": "update 5", "path": "D:/old"}, ours)
    assert "older build" in older and "D:/old" in older and "Quit Quick Notes" in older
    assert "older build" in build_info.mismatch_message(None, ours)          # no version reported at all
    assert "NEWER" in build_info.mismatch_message({"number": 7, "path": "x"}, ours)
    assert "different copy" in build_info.mismatch_message({"number": 6, "path": "D:/other"}, ours)
