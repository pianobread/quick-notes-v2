"""CPU profile of one scenario. argv: scenario, mode(wall|prof)"""
from common import *
import json, time, cProfile, pstats, random
scen, mode = sys.argv[1], sys.argv[2]
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
pr = cProfile.Profile() if mode == "prof" else None
qapp = QApplication(sys.argv)

def QA():
    from app.application import QuickNotesApp
    a = QuickNotesApp(qapp); a.start(); qapp.processEvents(); return a

def eqs(n):
    return [rf"\frac{{{i}x^2+\sqrt{{{i}+1}}}}{{\sum_{{k=0}}^{{n}} k^{i%5+1}}}+\int_0^{{{i+1}}} e^{{-t^2}}dt" for i in range(n)]

work = None
if scen == "startup":
    def work():
        import app.application
        a = QA()
elif scen in ("open_note_cold", "open_note_warm"):
    app = QA()
    from equations.model import encode_equation_uri
    html = "".join(f'<p>Line {i} text <img src="{encode_equation_uri(l)}"> more</p>' for i, l in enumerate(eqs(50)))
    app.window.show(); app.window.resize(900, 700)
    if scen == "open_note_warm":
        app.window.load_note_html(html); qapp.processEvents(); app.window.clear_editor()
    def work():
        app.window.load_note_html(html); qapp.processEvents()
        sb = app.window.editor.verticalScrollBar()
        for p in range(0, sb.maximum() + 1, 150):
            sb.setValue(p); app.window.editor.viewport().grab()
elif scen == "typing_autosave":
    app = QA()
    lorem = "Lorem ipsum dolor sit amet. " * 40
    for i in range(500): app.repository.create(content_html=f"<p>{i} {lorem}</p>", plain_text=f"{i} {lorem}")
    app._refresh_note_list(); qapp.processEvents()
    ed = app.window.editor; ed.setFocus()
    def work():
        for i in range(100):
            QTest.keyClick(ed, "a"); 
            if i % 20 == 19:
                app.window._emit_content_edited(); qapp.processEvents()
elif scen == "eq_dialog_visual":
    app = QA(); ed = app.window.editor; ed.set_equation_prefs([], "visual", True)
    from PySide6.QtWidgets import QDialog
    times = {}
    def work():
        from ui.equation_dialog import EquationDialog
        d = EquationDialog(ed, mode="visual", foreground="#fff", font_size=16.0)
        d.show(); qapp.processEvents()
        w = d.editor
        t = time.perf_counter()
        for ch in "x^2/3+sqrt":
            QTest.keyClick(w, ch); 
        qapp.processEvents()
        d.deleteLater()
elif scen == "eq_dialog_latex":
    app = QA(); ed = app.window.editor
    def work():
        from ui.equation_dialog import EquationDialog
        d = EquationDialog(ed, mode="text", foreground="#fff", font_size=16.0)
        d.show(); qapp.processEvents()
        f = d.text_field
        for ch in r"\frac{a+b}{c}+\int_0^1 x^2dx":
            QTest.keyClick(f, ch); d._update_preview()
        qapp.processEvents(); d.deleteLater()
elif scen == "pdf_export":
    app = QA()
    from pdfexport.exporter import export_notes_to_pdf_bytes
    from equations.model import encode_equation_uri
    html = "".join(f'<p>Line {i} text <img src="{encode_equation_uri(l)}"> more</p>' for i, l in enumerate(eqs(20)))
    n = app.repository.create(content_html=html, plain_text="x")
    def work():
        res = export_notes_to_pdf_bytes([n])
        print("pdf bytes", len(res.pdf_bytes), file=sys.stderr)
elif scen == "library_5000":
    app = QA()
    lorem = "Lorem ipsum dolor sit amet. " * 40
    for i in range(5000): app.repository.create(content_html=f"<p>{i} {lorem}</p>", plain_text=f"{i} {lorem}")
    def work():
        app._refresh_note_list(); qapp.processEvents()
        app.search_notes("Note 49"); qapp.processEvents()
        app.search_notes("ipsum"); qapp.processEvents()

if mode == "prof": pr.enable()
t0 = time.perf_counter(); work(); wall = (time.perf_counter() - t0) * 1000
if mode == "prof": pr.disable()
res = {"scenario": scen, "mode": mode, "wall_ms": round(wall, 1)}
if mode == "prof":
    def sub(fn):
        f = fn[0].replace("\\", "/")
        if not f.startswith(APP + "/"): return None
        r = f[len(APP) + 1:]
        m = [("equations/wysiwyg/", "Visual equation editor"),
             ("equations/ratex_bridge", "RaTeX bridge + native engine"), ("equations/renderer", "RaTeX bridge + native engine"),
             ("equations/", "Equation cache and SVG"),
             ("ui/equation", "Equation dialog UI"), ("ui/latex_line_edit", "Equation dialog UI"),
             ("ui/editor", "Note editor and inline images"), ("ui/inline_images", "Note editor and inline images"),
             ("ui/", "Main window and note list"), ("storage/", "Storage (SQLite)"), ("pdfexport/", "PDF export"),
             ("app/", "App logic"), ("utils/", "Utilities")]
        for p, n in m:
            if r.startswith(p): return n
        return "Utilities"
    st = pstats.Stats(pr); agg = {}; 
    OTHER = "Qt event loop, painting, libraries"
    for fn, (cc, nc, tt, ct, callers) in st.stats.items():
        s = sub(fn)
        if s: agg[s] = agg.get(s, 0) + tt; continue
        # library / builtin: charge each caller's subsystem (one level), else OTHER
        if not callers: agg[OTHER] = agg.get(OTHER, 0) + tt; continue
        for cf, (ccc, cnc, ctt, cct) in callers.items():
            cs = sub(cf) or OTHER
            agg[cs] = agg.get(cs, 0) + ctt
    tot = sum(agg.values())
    res["prof_total_ms"] = round(tot * 1000, 1)
    res["share"] = {k: round(v / tot * 100, 1) for k, v in sorted(agg.items(), key=lambda x: -x[1])}
    top = sorted(st.stats.items(), key=lambda x: -x[1][2])[:8]
    res["top"] = [(os.path.basename(f[0]) + ":" + f[2], round(v[2] * 1000, 1)) for f, v in top]
print("RESULT " + json.dumps(res))
