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


def _run_loop(qapp, ms=500):
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _request_in_child(command, name):
    import subprocess
    import sys
    from pathlib import Path

    project = str(Path(__file__).resolve().parent.parent)
    code = (
        "import sys; sys.path.insert(0, %r);"
        "from PySide6.QtCore import QCoreApplication;"
        "from utils.activation import %s;"
        "app = QCoreApplication([]);"
        "ok, info = %s(%r, 5000);"
        "sys.exit(0 if ok and isinstance(info, dict) else 3)"
    ) % (project, command, command, name)
    return subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})


def _wait_child(child, qapp):
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: loop.quit() if child.poll() is not None else None)
    timer.start()
    QTimer.singleShot(15000, loop.quit)
    loop.exec()
    timer.stop()
    if child.poll() is None:
        child.kill()
    return child.returncode


def test_quit_request_runs_on_quit_once_after_the_reply(qapp):
    shown, quits = [], []
    server = ActivationServer("pytest-quit", lambda: shown.append(True), on_quit=lambda: quits.append(True))
    assert server.start()
    child = _request_in_child("request_quit", "pytest-quit")
    code = _wait_child(child, qapp)
    _run_loop(qapp)
    server.stop()
    assert code == 0  # the client got "ok <json>" back
    assert quits == [True]
    assert shown == []


def test_quit_request_is_ignored_without_on_quit(qapp):
    shown = []
    server = ActivationServer("pytest-quit-ignored", lambda: shown.append(True))
    assert server.start()
    child = _request_in_child("request_quit", "pytest-quit-ignored")
    code = _wait_child(child, qapp)
    _run_loop(qapp)
    server.stop()
    assert code == 0
    assert shown == []


def test_show_does_not_quit(qapp):
    shown, quits = [], []
    server = ActivationServer("pytest-show-noquit", lambda: shown.append(True), on_quit=lambda: quits.append(True))
    assert server.start()
    child = _request_in_child("ask_running_instance", "pytest-show-noquit")
    assert _wait_child(child, qapp) == 0
    _run_loop(qapp)
    server.stop()
    assert shown == [True] and quits == []


def test_a_failing_on_quit_does_not_break_the_server(qapp):
    def boom():
        raise RuntimeError("nope")

    server = ActivationServer("pytest-quit-boom", lambda: None, on_quit=boom)
    assert server.start()
    child = _request_in_child("request_quit", "pytest-quit-boom")
    assert _wait_child(child, qapp) == 0
    _run_loop(qapp)
    child2 = _request_in_child("ask_running_instance", "pytest-quit-boom")
    assert _wait_child(child2, qapp) == 0
    server.stop()
