import pytest
from PySide6.QtWidgets import QApplication

from equations.advanced_editor import (
    DEFAULT_IDLE_TIMEOUT_SECONDS,
    DEFAULT_INACTIVE_RELEASE_SECONDS,
    WebViewLifecycleManager,
    try_convert_to_basic,
)


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    """QTimer needs an application instance to exist, even in tests that
    never enter the event loop. Use a full QApplication (not just
    QCoreApplication) so the process-wide singleton stays compatible with
    other test modules that do need GUI/painting support (see
    test_equation_resources.py)."""
    app = QApplication.instance() or QApplication([])
    yield app


def test_defaults_match_implementation_plan_section_14():
    manager = WebViewLifecycleManager()
    assert manager.idle_timeout_seconds == DEFAULT_IDLE_TIMEOUT_SECONDS == 5 * 60
    assert manager.inactive_release_seconds == DEFAULT_INACTIVE_RELEASE_SECONDS == 1 * 60


def test_configure_updates_timeouts():
    manager = WebViewLifecycleManager()
    manager.configure(idle_timeout_seconds=30, inactive_release_seconds=15)
    assert manager.idle_timeout_seconds == 30
    assert manager.inactive_release_seconds == 15


def test_configure_ignores_none_and_clamps_to_at_least_one_second():
    manager = WebViewLifecycleManager(idle_timeout_seconds=30, inactive_release_seconds=15)
    manager.configure(idle_timeout_seconds=None, inactive_release_seconds=0)
    assert manager.idle_timeout_seconds == 30  # unchanged
    assert manager.inactive_release_seconds == 1  # clamped up from 0


def test_notify_used_arms_idle_timer_with_configured_interval():
    manager = WebViewLifecycleManager(idle_timeout_seconds=42)
    manager.notify_used()
    assert manager._idle_timer.isActive()
    assert manager._idle_timer.interval() == 42 * 1000


def test_idle_timeout_emits_should_recycle():
    manager = WebViewLifecycleManager()
    received = []
    manager.should_recycle.connect(lambda: received.append(True))
    manager.notify_used()
    manager._idle_timer.timeout.emit()  # simulate expiry without waiting
    assert received == [True]


def test_app_hidden_then_inactive_timeout_emits_should_release():
    manager = WebViewLifecycleManager()
    received = []
    manager.should_release.connect(lambda: received.append(True))
    manager.notify_app_hidden()
    assert manager._inactive_timer.isActive()
    manager._inactive_timer.timeout.emit()
    assert received == [True]


def test_app_shown_cancels_pending_release():
    manager = WebViewLifecycleManager()
    manager.notify_app_hidden()
    assert manager._inactive_timer.isActive()
    manager.notify_app_shown()
    assert not manager._inactive_timer.isActive()


def test_notify_used_cancels_pending_release():
    """Reopening the advanced editor should cancel any pending full
    release -- the instance is about to be used again."""
    manager = WebViewLifecycleManager()
    manager.notify_app_hidden()
    assert manager._inactive_timer.isActive()
    manager.notify_used()
    assert not manager._inactive_timer.isActive()
    assert manager._idle_timer.isActive()


def test_stop_cancels_both_timers():
    manager = WebViewLifecycleManager()
    manager.notify_used()
    manager.notify_app_hidden()
    manager.stop()
    assert not manager._idle_timer.isActive()
    assert not manager._inactive_timer.isActive()


def test_try_convert_to_basic_returns_latex_when_simple():
    assert try_convert_to_basic(r"\frac{a}{b}") == r"\frac{a}{b}"


def test_try_convert_to_basic_returns_none_for_advanced_only_constructs():
    assert try_convert_to_basic(r"\begin{pmatrix}a&b\end{pmatrix}") is None
    assert try_convert_to_basic(r"\sum_{i=0}^n i") is None
