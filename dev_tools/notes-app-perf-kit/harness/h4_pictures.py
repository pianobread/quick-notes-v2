from common import *
import json, base64
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QColor, QPainter
from PySide6.QtCore import QBuffer, QIODevice
qapp = QApplication(sys.argv)
from app.application import QuickNotesApp
app = QuickNotesApp(qapp); app.start(); qapp.processEvents()
ed = app.window.editor; h = ed._image_handler
import random
def mkimg(w,hh,seed):
    im = QImage(w,hh,QImage.Format.Format_RGB32); 
    random.seed(seed); p=QPainter(im); 
    for k in range(400):
        p.fillRect(random.randrange(w),random.randrange(hh),200,200,QColor(random.randrange(256),random.randrange(256),random.randrange(256)))
    p.end(); return im
def uri(im):
    b=QBuffer(); b.open(QIODevice.OpenModeFlag.WriteOnly); im.save(b,"PNG"); 
    return "data:image/png;base64,"+base64.b64encode(bytes(b.data())).decode(), len(b.data())
def snap(): gc.collect(); qapp.processEvents(); return rss_mb()
out={}
r0=snap()
# 30 distinct 4000x3000 photos in one note (the handler keeps 24 decoded full-res)
imgs=[]; total_png=0
for i in range(30):
    u,n=uri(mkimg(4000,3000,i)); imgs.append(u); total_png+=n
out["png_total_MB"]=round(total_png/1048576,1)
html="".join(f'<p><img src="{u}" width="400"></p>' for u in imgs)
out["html_MB"]=round(len(html)/1048576,1)
r1=snap(); out["after_building_uris_MB"]=round(r1-r0,1)
app.window.load_note_html(html); qapp.processEvents()
app.window.show(); app.window.resize(900,700)
# scroll through whole doc so every image is painted
from PySide6.QtGui import QPixmap
sb=ed.verticalScrollBar()
for pos in range(0, sb.maximum()+1, 120):
    sb.setValue(pos); ed.viewport().grab()
r2=snap(); out["after_scroll_through_30_photos_MB"]=round(r2-r1,1)
out["decoded_len"]=len(h._decoded); out["scaled_len"]=len(h._scaled)
dec=sum(i.sizeInBytes() for i in h._decoded.values() if i is not None)/1048576
out["decoded_cache_MB"]=round(dec,1)
# autosave cost
import time
t=time.time(); s=ed.toHtml(); out["toHtml_ms"]=round((time.time()-t)*1000,1); out["toHtml_MB"]=round(len(s)/1048576,1)
from utils.html_text import html_to_plain_text
t=time.time(); html_to_plain_text(s); out["html_to_plain_ms"]=round((time.time()-t)*1000,1)
t=time.time(); app.note_manager.save_current_note(s); out["save_ms"]=round((time.time()-t)*1000,1)
r3=snap(); out["after_save_MB"]=round(r3-r2,1)
# switch to empty note and back: does memory drop?
app.window.clear_editor(); r4=snap(); out["after_clear_MB"]=round(r4-r2,1)
print(json.dumps(out))
