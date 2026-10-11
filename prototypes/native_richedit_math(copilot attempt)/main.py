"""Standalone Windows Rich Edit TOM math prototype."""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import POINTER, byref, c_int32, c_long, c_ssize_t, c_ulong, c_void_p, c_wchar_p
from ctypes import wintypes

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QMainWindow, QPushButton
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

if sys.platform != "win32":
    raise RuntimeError("This prototype requires Windows.")

user32 = ctypes.WinDLL("user32", use_last_error=True)
oleaut32 = ctypes.WinDLL("oleaut32", use_last_error=True)
ctypes.WinDLL("msftedit.dll")

HWND = wintypes.HWND
HRESULT = c_long
IID = ctypes.c_byte * 16

user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, HWND, wintypes.HMENU, wintypes.HINSTANCE, c_void_p]
user32.CreateWindowExW.restype = HWND
user32.SendMessageW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendMessageW.restype = c_ssize_t
user32.MoveWindow.argtypes = [HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
user32.SetFocus.argtypes = [HWND]

EM_GETOLEINTERFACE = 0x043C
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_VSCROLL = 0x00200000
WS_HSCROLL = 0x00100000
ES_MULTILINE = 0x0004
ES_AUTOVSCROLL = 0x0040
ES_AUTOHSCROLL = 0x0080
ES_NOHIDESEL = 0x0100
ES_WANTRETURN = 0x1000

tomTeX = 0x800000
tomMathAutoCorrect = 0x100000
tomMathAlphabetics = 0x200000
tomNeedTermOp = 0x8000000
tomDocMathBuild = 0x80

IID_ITEXTDOCUMENT2 = bytes.fromhex("e0f541c20672d811a2c700a0d1d6c6b3")
IID_ITEXTDOCUMENT = bytes.fromhex("c097c48cdfa1ce11809800aa0047be5d")
IID_ITEXTRANGE2 = bytes.fromhex("e2f541c20672d811a2c700a0d1d6c6b3")


def check_hresult(result: int, operation: str) -> None:
    if result < 0:
        raise OSError(f"{operation} failed: HRESULT 0x{result & 0xFFFFFFFF:08X}")


def vtable_call(pointer: int, index: int, restype, *argtypes):
    table = ctypes.cast(pointer, POINTER(c_void_p))[0]
    address = ctypes.cast(table, POINTER(c_void_p))[index]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(address)


def query_interface(pointer: int, iid_bytes: bytes) -> int:
    iid = (ctypes.c_byte * 16).from_buffer_copy(iid_bytes)
    result = c_void_p()
    query = vtable_call(pointer, 0, HRESULT, POINTER(IID), POINTER(c_void_p))
    check_hresult(query(pointer, byref(iid), byref(result)), "QueryInterface")
    if result.value is None:
        raise OSError("QueryInterface returned a null interface")
    return result.value


def release(pointer: int | None) -> None:
    if pointer:
        vtable_call(pointer, 2, c_ulong)(pointer)


def alloc_bstr(value: str) -> c_void_p:
    oleaut32.SysAllocString.argtypes = [c_wchar_p]
    oleaut32.SysAllocString.restype = c_void_p
    return c_void_p(oleaut32.SysAllocString(value))


def free_bstr(value: c_void_p) -> None:
    if value.value and value.value >= 4096:
        oleaut32.SysFreeString(value)


class TomMath:
    def __init__(self, hwnd: int):
        ole = c_void_p()
        user32.SendMessageW(HWND(hwnd), EM_GETOLEINTERFACE, 0, ctypes.cast(byref(ole), c_void_p).value)
        if not ole.value:
            raise OSError("EM_GETOLEINTERFACE returned no IRichEditOle")
        document = query_interface(ole.value, IID_ITEXTDOCUMENT)
        self.document = query_interface(document, IID_ITEXTDOCUMENT2)
        release(document)
        release(ole.value)
        set_property = vtable_call(self.document, 58, HRESULT, c_int32, c_int32)
        check_hresult(set_property(self.document, tomDocMathBuild, tomTeX | tomMathAutoCorrect | tomMathAlphabetics), "ITextDocument2.SetProperty(tomDocMathBuild)")

    def _range(self) -> int:
        text_range = c_void_p()
        # Range2 is the documented ITextDocument2 factory for ITextRange2.
        call = vtable_call(self.document, 53, HRESULT, c_int32, c_int32, POINTER(c_void_p))
        check_hresult(call(self.document, 0, 0, byref(text_range)), "ITextDocument2.Range2")
        if text_range.value is None:
            raise OSError("ITextDocument2.Range2 returned a null range")
        length = c_int32()
        get_length = vtable_call(text_range.value, 22, HRESULT, POINTER(c_int32))
        check_hresult(get_length(text_range.value, byref(length)), "ITextRange2.GetStoryLength")
        set_range = vtable_call(text_range.value, 28, HRESULT, c_int32, c_int32)
        check_hresult(set_range(text_range.value, 0, length.value), "ITextRange2.SetRange")
        return text_range.value

    def load_tex(self, tex: str) -> None:
        selection = self._range()
        try:
            text = alloc_bstr(tex)
            try:
                # Rich Edit 4.1 exposes SetText2 but returns E_NOTIMPL for
                # this range. The inherited TOM SetText is the working
                # insertion API; BuildUpMath then converts the linear TeX.
                set_text = vtable_call(selection, 8, HRESULT, c_void_p)
                check_hresult(set_text(selection, text), "ITextRange.SetText")
                build = vtable_call(selection, 86, HRESULT, c_int32)
                result = build(selection, tomTeX | tomMathAutoCorrect | tomMathAlphabetics | tomNeedTermOp)
                print(f"BuildUpMath HRESULT: 0x{result & 0xFFFFFFFF:08X}", flush=True)
                check_hresult(result, "ITextRange2.BuildUpMath")
            finally:
                free_bstr(text)
        finally:
            release(selection)

    def export_tex(self) -> str:
        selection = self._range()
        try:
            value = c_void_p()
            get_text = vtable_call(selection, 7, HRESULT, POINTER(c_void_p))
            check_hresult(get_text(selection, byref(value)), "ITextRange.GetText")
            try:
                return ctypes.wstring_at(value.value) if value.value else ""
            finally:
                free_bstr(value)
        finally:
            release(selection)


class NativeRichEdit(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setMinimumSize(600, 320)
        self._hwnd = None
        self._tom = None
        QTimer.singleShot(0, self._create_control)

    def _create_control(self):
        self._hwnd = user32.CreateWindowExW(0, "RICHEDIT50W", "", WS_CHILD | WS_VISIBLE | WS_VSCROLL | WS_HSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_AUTOHSCROLL | ES_NOHIDESEL | ES_WANTRETURN, 0, 0, self.width(), self.height(), HWND(int(self.winId())), None, None, None)
        if not self._hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self._tom = TomMath(self._hwnd)
        user32.SetFocus(self._hwnd)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._hwnd:
            user32.MoveWindow(self._hwnd, 0, 0, self.width(), self.height(), True)

    def load_tex(self, tex: str):
        if not self._tom:
            raise RuntimeError("Rich Edit is not ready yet")
        self._tom.load_tex(tex)
        user32.SetFocus(self._hwnd)

    def export_tex(self) -> str:
        if not self._tom:
            raise RuntimeError("Rich Edit is not ready yet")
        return self._tom.export_tex()


SAMPLES = [r"x^2", r"\frac{a}{b}", r"\sqrt{x+1}", r"\int_0^\infty e^{-x}\,dx", r"\sum_{i=0}^{n} x_i", r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}", r"\begin{cases} x^2 & x > 0 \\ 0 & x \le 0 \end{cases}"]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Native RichEdit graphical math prototype")
        self.resize(1100, 720)
        self.started = time.perf_counter()
        self.editor = NativeRichEdit()
        self.samples = QComboBox()
        self.samples.addItems(SAMPLES)
        load = QPushButton("Load and build equation")
        export = QPushButton("Export TeX to console")
        diagnostics = QPushButton("Print Windows process diagnostics")
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        status = QLabel("Native RichEdit child window; click the equation and edit it directly.")
        load.clicked.connect(self.load_sample)
        export.clicked.connect(self.export_tex)
        diagnostics.clicked.connect(self.print_diagnostics)
        controls = QWidget()
        layout = QVBoxLayout(controls)
        layout.addWidget(self.samples)
        layout.addWidget(load)
        layout.addWidget(export)
        layout.addWidget(diagnostics)
        layout.addWidget(status)
        layout.addWidget(self.editor, 1)
        layout.addWidget(self.output)
        self.setCentralWidget(controls)
        QTimer.singleShot(300, self.load_sample)

    def load_sample(self):
        try:
            self.editor.load_tex(self.samples.currentText())
            print(f"Loaded TeX: {self.samples.currentText()!r}", flush=True)
            self.output.setPlainText("Loaded. Edit the equation, then export it.")
            self.export_tex()
        except Exception as error:
            print(f"Load failed: {error}", flush=True)
            self.output.setPlainText(str(error))

    def export_tex(self):
        try:
            value = self.editor.export_tex()
            print(f"Exported TeX: {value!r}", flush=True)
            self.output.setPlainText(value)
        except Exception as error:
            print(f"Export failed: {error}", flush=True)
            self.output.setPlainText(str(error))

    def print_diagnostics(self):
        process_id = os.getpid()
        processes = os.popen("tasklist /FI \"PID eq %d\" /FO CSV /NH" % process_id).read().strip()
        print(f"Startup-to-window: {time.perf_counter() - self.started:.3f}s", flush=True)
        print(f"Python PID: {process_id}", flush=True)
        print(f"tasklist: {processes}", flush=True)
        print("No child process is created by this prototype; verify with Task Manager.", flush=True)


app = QApplication(sys.argv)
window = MainWindow()
window.show()
print("Native RichEdit prototype started. Use the controls, then close the window.", flush=True)
sys.exit(app.exec())