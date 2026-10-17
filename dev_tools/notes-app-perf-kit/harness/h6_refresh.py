from common import *
import json, time, resource
from PySide6.QtWidgets import QApplication
qapp = QApplication(sys.argv)
from app.application import QuickNotesApp
app = QuickNotesApp(qapp); app.start(); qapp.processEvents()
def snap(): gc.collect(); qapp.processEvents(); return rss_mb()
out={}
lorem="Lorem ipsum dolor sit amet. "*40
for i in range(2000): app.repository.create(content_html=f"<p>{i} {lorem}</p>", plain_text=f"{i} {lorem}")
app._refresh_note_list(); r=[snap()]
for k in range(5):
    for j in range(20): app._refresh_note_list(); qapp.processEvents()
    r.append(round(snap(),1))
out["rss_after_each_20_refreshes_2000notes"]=r
# heavy notes: 60 notes x 2MB html (image-heavy)
big="<p>"+("A"*2_000_000)+"</p>"
for i in range(60): app.repository.create(content_html=big, plain_text="x")
r0=snap(); t=time.time()
app.note_manager.get_all_notes(); dt=(time.time()-t)*1000
out["get_all_with_60x2MB_notes_ms"]=round(dt)
before=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
for j in range(5): app.note_manager.get_all_notes()
out["peak_rss_MB_after_get_all"]=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1)
out["rss_before_MB"]=round(r0,1)
t=time.time(); app.save_current_note("<p>typing</p>"); out["autosave_total_ms_incl_refresh"]=round((time.time()-t)*1000)
print(json.dumps(out))
