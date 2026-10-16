import multiprocessing
import sys

import pytest

from utils.instance_guard import InstanceGuard, InstanceGuardError


def _try_acquire(lock_path, queue):
    guard = InstanceGuard("pytest-proc", lock_path)
    queue.put(guard.acquire())
    guard.release()


def test_second_guard_is_refused_then_allowed_after_release(tmp_path):
    lock = tmp_path / "instance.lock"
    first = InstanceGuard("pytest-a", lock)
    second = InstanceGuard("pytest-a", lock)
    assert first.acquire() is True
    assert second.acquire() is False
    first.release()
    assert second.acquire() is True
    second.release()


def test_guard_in_other_process_is_refused_while_held(tmp_path):
    lock = tmp_path / "instance.lock"
    guard = InstanceGuard("pytest-b", lock)
    assert guard.acquire()
    queue = multiprocessing.get_context("spawn").Queue()
    proc = multiprocessing.get_context("spawn").Process(target=_try_acquire, args=(lock, queue))
    proc.start()
    proc.join(30)
    assert queue.get(timeout=5) is False
    guard.release()


def test_lock_is_released_when_holder_process_dies(tmp_path):
    """No stale locks: the OS drops the lock when the owner is killed."""
    import subprocess
    import time

    lock = tmp_path / "instance.lock"
    code = (
        "import sys, time; sys.path.insert(0, %r);"
        "from utils.instance_guard import InstanceGuard;"
        "g = InstanceGuard('pytest-c', %r); assert g.acquire(); print('held', flush=True); time.sleep(60)"
    ) % (str(__import__("pathlib").Path(__file__).resolve().parent.parent), str(lock))
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "held"
        probe = InstanceGuard("pytest-c", lock)
        assert probe.acquire() is False
        child.kill()
        child.wait(10)
        deadline = time.time() + 10
        got = False
        while time.time() < deadline and not got:
            got = probe.acquire()
            time.sleep(0.1)
        assert got, "lock was not released after the owner was killed"
        probe.release()
    finally:
        if child.poll() is None:
            child.kill()


def test_guard_fails_closed_on_unusable_lock_path(tmp_path):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x")
    guard = InstanceGuard("pytest-d", blocker / "instance.lock")
    with pytest.raises(InstanceGuardError):
        guard.acquire()


def test_info_file_is_advisory_and_cleaned_up(tmp_path):
    guard = InstanceGuard("pytest-e", tmp_path / "instance.lock")
    guard.acquire()
    info = guard.read_info()
    assert info["pid"] > 0 and info["profile"] == "pytest-e"
    guard.release()
    assert guard.read_info() == {}
