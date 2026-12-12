from utils import taskbar


class FakeUser32:
    def __init__(self):
        self.classes = {1: "Shell_TrayWnd", 2: "Shell_SecondaryTrayWnd", 3: "OtherWindow"}
        self.visible = {1: True, 2: True}
        self.calls = []

    def FindWindowW(self, class_name, _window_name):
        return 1 if class_name == "Shell_TrayWnd" else 0

    def EnumWindows(self, callback, lparam):
        for hwnd in self.classes:
            callback(hwnd, lparam)
        return True

    def GetClassNameW(self, hwnd, buffer, _capacity):
        name = self.classes[hwnd]
        buffer.value = name
        return len(name)

    def IsWindowVisible(self, hwnd):
        return self.visible.get(hwnd, False)

    def ShowWindow(self, hwnd, command):
        self.calls.append((hwnd, command))
        self.visible[hwnd] = command == taskbar._SW_SHOW
        return True


def test_toggle_hides_primary_and_secondary_taskbars(monkeypatch):
    taskbar._hidden_by_this_process = False
    api = FakeUser32()
    monkeypatch.setattr(taskbar.sys, "platform", "win32")

    assert taskbar.toggle_taskbar_visibility(user32=api) is True

    assert api.visible == {1: False, 2: False}
    assert api.calls == [(1, taskbar._SW_HIDE), (2, taskbar._SW_HIDE)]
    assert taskbar._hidden_by_this_process is True


def test_toggle_restores_taskbars_on_next_press(monkeypatch):
    taskbar._hidden_by_this_process = False
    api = FakeUser32()
    monkeypatch.setattr(taskbar.sys, "platform", "win32")

    assert taskbar.toggle_taskbar_visibility(user32=api) is True
    assert taskbar.toggle_taskbar_visibility(user32=api) is True

    assert api.visible == {1: True, 2: True}
    assert api.calls == [
        (1, taskbar._SW_HIDE),
        (2, taskbar._SW_HIDE),
        (1, taskbar._SW_SHOW),
        (2, taskbar._SW_SHOW),
    ]
    assert taskbar._hidden_by_this_process is False


def test_shutdown_restores_taskbar_hidden_by_this_process(monkeypatch):
    taskbar._hidden_by_this_process = False
    api = FakeUser32()
    monkeypatch.setattr(taskbar.sys, "platform", "win32")

    assert taskbar.toggle_taskbar_visibility(user32=api) is True
    assert taskbar.restore_taskbar_visibility(user32=api) is True

    assert api.visible == {1: True, 2: True}
    assert api.calls == [
        (1, taskbar._SW_HIDE),
        (2, taskbar._SW_HIDE),
        (1, taskbar._SW_SHOW),
        (2, taskbar._SW_SHOW),
    ]
    assert taskbar._hidden_by_this_process is False


def test_shutdown_does_not_change_taskbar_when_process_did_not_hide_it(monkeypatch):
    taskbar._hidden_by_this_process = False
    api = FakeUser32()
    monkeypatch.setattr(taskbar.sys, "platform", "win32")

    assert taskbar.restore_taskbar_visibility(user32=api) is True
    assert api.calls == []


def test_toggle_is_a_noop_off_windows(monkeypatch):
    taskbar._hidden_by_this_process = False
    monkeypatch.setattr(taskbar.sys, "platform", "linux")

    assert taskbar.toggle_taskbar_visibility(user32=object()) is False
