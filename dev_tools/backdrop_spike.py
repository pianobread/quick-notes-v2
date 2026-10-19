"""Backdrop spike: try the Acrylic / Mica combinations on THIS PC and see which one works.

Run on Windows (from the project folder, with the app's Python):

    python dev_tools/backdrop_spike.py

A small frameless window opens. Press 1-5 to switch modes; the window shows what was
applied, and the same text is printed in the console. Tell me which numbers look right
(you should see the desktop blurred through the window) and which show a white border
or no effect, together with the build number printed at the top.

  1  Acrylic, accent policy on a translucent window     (what the app now uses for Acrylic)
  2  Mica, DWM backdrop on a normal window              (what the app now uses for Mica)
  3  System Acrylic (DWM) on a normal window
  4  System Acrylic (DWM) on a translucent window       (what the OLD code did)
  5  Solid translucent (no effect)
Esc closes.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from utils import win_backdrop as wb

MODES = {
    "1": ("Acrylic (accent policy), translucent window", "acrylic", True),
    "2": ("Mica (DWM), normal window", "mica", False),
    "3": ("System Acrylic (DWM), normal window", "dwm-acrylic", False),
    "4": ("System Acrylic (DWM), translucent window  [old behaviour]", "dwm-acrylic", True),
    "5": ("Solid translucent", "solid", True),
}


class Spike(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.resize(560, 300)
        self.label = QLabel("")
        self.label.setWordWrap(True)
        self.label.setStyleSheet("color: white; font-size: 14px; background: transparent;")
        lay = QVBoxLayout(self)
        lay.addWidget(self.label)
        self.mode = "5"
        self._translucent = True
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def set_mode(self, key: str) -> None:
        title, kind, translucent = MODES[key]
        self.mode = key
        was_visible = self.isVisible()
        if was_visible:
            self.hide()
        self.setAttribute(Qt.WA_TranslucentBackground, translucent)
        self._translucent = translucent
        self._title, self._kind = title, kind
        self.show()          # showEvent applies the effect

    def showEvent(self, e):
        super().showEvent(e)
        hwnd = int(self.winId())
        build = wb.windows_build()
        if self._kind == "dwm-acrylic":
            wb.clear(hwnd)
            lines = [
                wb._dwm_set_attribute(hwnd, wb.DWMWA_USE_IMMERSIVE_DARK_MODE, 1),
                wb._dwm_extend_frame(hwnd, -1),
                wb._dwm_set_attribute(hwnd, wb.DWMWA_SYSTEMBACKDROP_TYPE, wb.DWMSBT_TRANSIENTWINDOW),
            ]
            text = f"system acrylic calls -> {[hex(x & 0xFFFFFFFF) for x in lines]}"
        else:
            res = wb.apply(hwnd, self._kind, dark=True, tint_rgba=(20, 20, 30, 140))
            text = str(res)
        msg = f"Windows build {build}\nMode {self.mode}: {self._title}\n{text}\n\nKeys 1-5 switch mode, Esc closes."
        self.label.setText(msg)
        print(msg, flush=True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        if self._kind == "dwm-acrylic" or self._kind == "mica":
            if not self._translucent:
                p.setCompositionMode(QPainter.CompositionMode_Source)
                p.fillRect(self.rect(), QColor(0, 0, 0))
                p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            else:
                p.fillPath(path, QColor(0, 0, 0, 1))
        elif self._kind == "acrylic":
            p.fillPath(path, QColor(20, 20, 30, 1))
        else:
            p.fillPath(path, QColor(30, 30, 40, 200))
        p.setPen(QColor(255, 255, 255, 90))
        p.drawPath(path)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
        elif e.text() in MODES:
            self.set_mode(e.text())


if __name__ == "__main__":
    if sys.platform != "win32":
        print("This spike only does something on Windows.")
    app = QApplication(sys.argv)
    w = Spike()
    w.set_mode("1")
    sys.exit(app.exec())
