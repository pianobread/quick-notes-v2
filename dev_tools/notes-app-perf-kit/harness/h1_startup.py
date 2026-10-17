from common import *
import time, json
stages = []
def mark(name):
    gc.collect(); stages.append((name, round(rss_mb(), 1)))
mark("python interpreter")
import PySide6.QtCore; mark("import QtCore")
import PySide6.QtGui; mark("import QtGui")
import PySide6.QtWidgets; mark("import QtWidgets")
import PySide6.QtSvg; mark("import QtSvg")
from PySide6.QtWidgets import QApplication
qapp = QApplication(sys.argv); mark("QApplication()")
import equations.renderer as r
from equations import resources
mark("import equations pkg")
import ui.main_window, ui.editor, ui.equation_dialog, ui.settings_window, ui.data_dialog
import storage.notes_repository, pdfexport
mark("import app modules (ui/storage/pdfexport)")
from app.application import QuickNotesApp
app = QuickNotesApp(qapp); mark("QuickNotesApp() (DB, window, tray)")
app.start(); qapp.processEvents(); mark("start()+show window")
r.render_svg(r"\frac{a}{b}"); mark("first equation render (loads native lib)")
from PySide6.QtGui import QColor
resources.equation_vector(r"\int_0^1 x^2 dx", QColor("#fff")); mark("first vector equation")
print(json.dumps(stages))
libs = smaps_by_lib()
json.dump({"stages": stages, "smaps": libs}, open("h1.json","w"))
