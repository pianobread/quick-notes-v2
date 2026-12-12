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
    api = FakeUser32()
    monkeypatch.setattr(taskbar.sys, "platform", "win32")

    assert taskbar.toggle_taskbar_visibility(user32=api) is True

    assert api.visible == {1: False, 2: False}
    assert api.calls == [(1, taskbar._SW_HIDE), (2, taskbar._SW_HIDE)]


def test_toggle_restores_taskbars_on_next_press(monkeypatch):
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


def test_toggle_is_a_noop_off_windows(monkeypatch):
    monkeypatch.setattr(taskbar.sys, "platform", "linux")

    assert taskbar.toggle_taskbar_visibility(user32=object()) is False
