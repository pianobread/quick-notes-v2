"""Dialog lifetime test: open/close N times, as-is vs with deleteLater()."""
from common import *
import json, time
which, variant, cycles = sys.argv[1], sys.argv[2], int(sys.argv[3])   # which: equation_visual|equation_text|settings|data
from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtCore import QObject, QEvent, QCoreApplication
qapp = QApplication(sys.argv)
from app.application import QuickNotesApp
app = QuickNotesApp(qapp); app.start(); qapp.processEvents()
ed = app.window.editor

def flush():
    qapp.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents(); gc.collect()

orig_exec = QDialog.exec
def fake_exec(self):
    self.show(); qapp.processEvents()
    if hasattr(self, "editor_kind") and hasattr(self, "set_mode"):
        pass
    self.accept()          # same path as pressing Insert/OK
    qapp.processEvents()
    return 1
QDialog.exec = fake_exec
if variant == "fixed":
    # emulate the one-line fix: delete the dialog once exec() returns
    def fixed_exec(self):
        r = fake_exec(self); self.deleteLater(); return r
    QDialog.exec = fixed_exec

def count_objs(root):
    return len(root.findChildren(QObject))

pre_modes = None
if which.startswith("equation"):
    mode = "visual" if which.endswith("visual") else "text"
    ed.set_equation_prefs([], mode, True)
    def one(): ed._open_equation_dialog("", None, mode)
    root = ed
elif which == "settings":
    from ui.settings_window import SettingsWindow
    def one(): app.open_settings()
    root = app.window
elif which == "data":
    def one(): app.open_data_dialog()
    root = app.window

flush()
rows = []
base_rss, base_objs = rss_mb(), count_objs(root)
rows.append((0, round(base_rss,1), base_objs))
t0 = time.time()
for i in range(1, cycles+1):
    one(); flush()
    if i in (1,5,10,25,50,100,200,300) and i <= cycles:
        rows.append((i, round(rss_mb(),1), count_objs(root)))
res = {"which": which, "variant": variant, "rows": rows, "secs": round(time.time()-t0,1)}
print(json.dumps(res))
