from common import *
import json, time, random
from PySide6.QtWidgets import QApplication
qapp = QApplication(sys.argv)
from app.application import QuickNotesApp
app = QuickNotesApp(qapp); app.start(); qapp.processEvents()
def snap(): gc.collect(); qapp.processEvents(); return rss_mb()
out={}
lorem = "Lorem ipsum dolor sit amet consectetur adipiscing elit. " * 40
r0=snap(); t=time.time()
repo=app.repository
for i in range(5000):
    repo.create(content_html=f"<p>Note {i} {lorem}</p>", plain_text=f"Note {i} {lorem}")
out["insert_5000_s"]=round(time.time()-t,1)
t=time.time(); app._refresh_note_list(); qapp.processEvents(); out["refresh_list_5000_ms"]=round((time.time()-t)*1000)
r1=snap(); out["list_5000_notes_MB"]=round(r1-r0,1)
t=time.time(); app.search_notes("Note 4999"); qapp.processEvents(); out["search_ms"]=round((time.time()-t)*1000)
t=time.time(); n=app.note_manager.get_all_notes(); out["get_all_notes_ms"]=round((time.time()-t)*1000); out["get_all_len"]=len(n)
# repeated refresh: leak?
r2=snap()
for i in range(20): app._refresh_note_list(); qapp.processEvents()
r3=snap(); out["20_more_refreshes_MB"]=round(r3-r2,1)
# note switching 200x
ids=[x.id for x in n[:200]]
for i in ids: app.open_note(i); qapp.processEvents()
r4=snap(); out["200_note_switches_MB"]=round(r4-r3,1)
# db size
out["db_MB"]=round(os.path.getsize(os.environ["QUICKNOTES_DATA_DIR"]+"/db/notes.db")/1048576,1)
print(json.dumps(out))
