"""Acrylic / Mica: which Win32 calls are made, in what order, and how the window reacts.

The Win32 calls themselves can only run on Windows; here they are replaced by a
recorder, so these tests check the logic (the right call sequence per style, the
fallback when a call fails, and the window kind Qt must use).
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from ui.backdrop import BackdropConfig, BackdropMixin
from utils import win_backdrop as wb

WIN11 = 26200


class Recorder:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def dwm_attr(self, hwnd, attribute, value):
        self.calls.append(("dwm", attribute, value))
        return -1 if ("dwm", attribute) in self.fail else 0

    def extend(self, hwnd, margin):
        self.calls.append(("extend", margin))
        return -1 if "extend" in self.fail else 0

    def accent(self, hwnd, state, flags, gradient):
        self.calls.append(("accent", state, flags, gradient))
        return -1 if "accent" in self.fail else 0


@pytest.fixture
def win(monkeypatch):
    def install(fail=()):
        rec = Recorder(fail)
        monkeypatch.setattr(wb, "is_windows", lambda: True)
        monkeypatch.setattr(wb, "_dwm_set_attribute", rec.dwm_attr)
        monkeypatch.setattr(wb, "_dwm_extend_frame", rec.extend)
        monkeypatch.setattr(wb, "_set_accent", rec.accent)
        return rec
    return install


def test_capabilities_by_build():
    assert wb.capabilities(19045) == {"solid": True, "acrylic": True, "mica": False}   # Windows 10 22H2
    assert wb.capabilities(22000)["mica"] is False                                      # Windows 11 21H2
    assert wb.capabilities(22621)["mica"] is True
    assert wb.capabilities(WIN11)["acrylic"] and wb.capabilities(WIN11)["mica"]
    assert wb.capabilities(0) == {"solid": True, "acrylic": False, "mica": False}       # not Windows


def test_gradient_packs_abgr():
    assert wb.tint_to_gradient(0x11, 0x22, 0x33, 0x80) == 0x80332211


def test_only_mica_needs_a_non_translucent_window():
    assert wb.needs_translucent_window("acrylic") and wb.needs_translucent_window("solid")
    assert not wb.needs_translucent_window("mica")


def test_acrylic_uses_the_accent_policy_and_never_the_dwm_backdrop(win):
    rec = win()
    res = wb.apply(1234, "acrylic", dark=True, tint_rgba=(1, 2, 3, 100), build=WIN11)
    assert res.ok
    accents = [c for c in rec.calls if c[0] == "accent"]
    assert accents[-1] == ("accent", wb.ACCENT_ENABLE_ACRYLICBLURBEHIND, 2, wb.tint_to_gradient(1, 2, 3, 100))
    # The old bug: asking DWM for its own acrylic backdrop on a translucent window.
    assert ("dwm", wb.DWMWA_SYSTEMBACKDROP_TYPE, wb.DWMSBT_TRANSIENTWINDOW) not in rec.calls
    assert ("dwm", wb.DWMWA_SYSTEMBACKDROP_TYPE, wb.DWMSBT_MAINWINDOW) not in rec.calls


def test_mica_extends_the_frame_before_setting_the_backdrop(win):
    rec = win()
    res = wb.apply(1234, "mica", dark=False, build=WIN11)
    assert res.ok
    extend_at = max(i for i, c in enumerate(rec.calls) if c == ("extend", -1))
    backdrop_at = max(i for i, c in enumerate(rec.calls)
                      if c == ("dwm", wb.DWMWA_SYSTEMBACKDROP_TYPE, wb.DWMSBT_MAINWINDOW))
    assert extend_at < backdrop_at
    assert ("dwm", wb.DWMWA_USE_IMMERSIVE_DARK_MODE, 0) in rec.calls
    assert ("dwm", wb.DWMWA_BORDER_COLOR, wb.DWMWA_COLOR_NONE) in rec.calls


def test_dark_flag_follows_the_theme(win):
    rec = win()
    wb.apply(1, "mica", dark=True, build=WIN11)
    assert ("dwm", wb.DWMWA_USE_IMMERSIVE_DARK_MODE, 1) in rec.calls


def test_switching_to_solid_removes_every_effect(win):
    rec = win()
    res = wb.apply(1, "solid", dark=True, build=WIN11)
    assert res.ok
    assert ("accent", wb.ACCENT_DISABLED, 0, 0) in rec.calls
    assert ("dwm", wb.DWMWA_SYSTEMBACKDROP_TYPE, wb.DWMSBT_NONE) in rec.calls
    assert ("extend", 0) in rec.calls


def test_failures_are_reported_not_hidden(win):
    win(fail={"accent"})
    res = wb.apply(1, "acrylic", dark=True, build=WIN11)
    assert not res.ok and "failed" in str(res)
    win(fail={("dwm", wb.DWMWA_SYSTEMBACKDROP_TYPE)})
    assert not wb.apply(1, "mica", dark=True, build=WIN11).ok


def test_old_windows_refuses_mica(win):
    win()
    res = wb.apply(1, "mica", dark=True, build=19045)
    assert not res.ok and "too old" in str(res)


def test_everything_is_a_noop_off_windows(monkeypatch):
    monkeypatch.setattr(wb, "is_windows", lambda: False)
    res = wb.apply(1, "acrylic", dark=True)
    assert not res.ok and res.steps == ["not on Windows"]
    wb.clear(1)


# ---- the window mixin ----------------------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def qt_app():
    return QApplication.instance() or QApplication([])


class Win(BackdropMixin, QWidget):
    def __init__(self):
        super().__init__()
        self.init_backdrop()

    def paintEvent(self, event):
        self.paint_backdrop()


def test_window_kind_follows_the_style(monkeypatch, win):
    win()
    monkeypatch.setattr(wb, "supported_styles", lambda build=None: ["solid", "acrylic", "mica"])
    w = Win()
    cfg = BackdropConfig(style="mica")
    w.configure_backdrop(cfg)
    assert w.effective_backdrop == "mica"
    assert not w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    w.configure_backdrop(BackdropConfig(style="acrylic"))
    assert w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    w.configure_backdrop(BackdropConfig(style="solid"))
    assert w.effective_backdrop == "solid"


def test_unsupported_style_falls_back_to_solid(monkeypatch):
    monkeypatch.setattr(wb, "supported_styles", lambda build=None: ["solid"])
    w = Win()
    w.configure_backdrop(BackdropConfig(style="mica"))
    assert w.effective_backdrop == "solid"
    assert w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


def test_failed_effect_falls_back_to_solid_when_shown(monkeypatch, win, qt_app):
    win(fail={"accent"})
    monkeypatch.setattr(wb, "supported_styles", lambda build=None: ["solid", "acrylic"])
    monkeypatch.setattr(wb, "windows_build", lambda: WIN11)
    w = Win()
    w.resize(200, 120)
    w.configure_backdrop(BackdropConfig(style="acrylic"))
    w.show()
    qt_app.processEvents()
    assert w.effective_backdrop == "solid" and w.backdrop_result is not None and not w.backdrop_result.ok
    w.close()


def test_painting_does_not_crash_in_any_style(monkeypatch, qt_app):
    monkeypatch.setattr(wb, "supported_styles", lambda build=None: ["solid", "acrylic", "mica"])
    for style in ("solid", "acrylic", "mica"):
        w = Win()
        w.resize(160, 100)
        w.configure_backdrop(BackdropConfig(style=style, radius=12))
        image = w.grab().toImage()
        assert not image.isNull()
