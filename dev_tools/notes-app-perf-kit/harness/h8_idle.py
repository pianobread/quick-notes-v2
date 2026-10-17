from common import *
import time, json
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
qapp = QApplication(sys.argv)
from app.application import QuickNotesApp
a = QuickNotesApp(qapp); a.start(); qapp.processEvents()
def run(label, secs):
    t0=time.process_time(); w0=time.time()
    QTimer.singleShot(int(secs*1000), qapp.quit); qapp.exec()
    cpu=time.process_time()-t0; wall=time.time()-w0
    print("RESULT", label, f"cpu {cpu*1000:.0f} ms over {wall:.1f} s = {cpu/wall*100:.2f}% of one core")
run("main window shown, idle", 10)
a.window.hide(); run("window hidden (tray), idle", 10)
