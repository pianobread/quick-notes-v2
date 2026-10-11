import sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMainWindow
from qtwebview2 import QtWebViewWidget

ROOT = Path(__file__).resolve().parent

app = QApplication(sys.argv)
win = QMainWindow()
win.setWindowTitle('Quick Notes equation prototype — WebView2')
win.resize(900, 650)
view = QtWebViewWidget(parent=win, url=(ROOT / 'index.html').as_uri(), debug=True)
win.setCentralWidget(view)
started = time.perf_counter()

def loaded(*args):
    print(f'Page-load event after {time.perf_counter()-started:.3f}s')

try:
    view.signals.page_loaded.connect(loaded)
except Exception:
    pass
win.show()
print('WebView2 prototype started. Close the window to exit.')
sys.exit(app.exec())
