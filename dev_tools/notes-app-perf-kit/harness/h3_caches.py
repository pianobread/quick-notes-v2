from common import *
import json, random
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor, QImage
qapp = QApplication(sys.argv)
from equations import resources, renderer
out = {}
def snap(): gc.collect(); return rss_mb()
r0 = snap()
# 1. vector cache: 512 distinct equations of moderate size
for i in range(512):
    resources.equation_vector(rf"\frac{{{i}x^2+\sqrt{{{i}}}}}{{\sum_{{k=0}}^{{n}} k^{i%7}}} + \int_0^{i+1} e^{{-t^2}}dt", QColor("#fff"))
r1 = snap(); out["vector_cache_512_eq_MB"] = round(r1-r0,1); out["vector_len"]=len(resources._vector_cache)
# 1b: 2000 distinct -> check bounded
for i in range(512, 2000):
    resources.equation_vector(rf"x_{{{i}}}+\frac{{{i}}}{{2}}", QColor("#fff"))
r2 = snap(); out["vector_cache_after_2000_MB"] = round(r2-r0,1); out["vector_len_after"]=len(resources._vector_cache)
# 2. image cache: 512 dialog-preview images at dpi 288
resources.clear_cache(); r0 = snap()
for i in range(512):
    resources.render_equation_image(rf"\frac{{{i}x^2+\sqrt{{{i}}}}}{{\sum_{{k=0}}^{{n}} k^{i%7}}} + \int_0^{i+1} e^{{-t^2}}dt")
r1 = snap(); out["image_cache_512_MB"] = round(r1-r0,1)
sizes=[im.sizeInBytes() for im in resources._image_cache._store.values()]
out["image_avg_KB"]=round(sum(sizes)/len(sizes)/1024,1)
# 3. failed keys: invalid latex typed repeatedly (every keystroke state)
resources.clear_cache(); r0=snap()
n=0
for i in range(20000):
    resources.equation_vector(rf"\frac{{{i}", QColor("#fff")); n+=1
r1=snap(); out["failed_keys_20000"]={"len":len(resources._failed_keys),"MB":round(r1-r0,2)}
# does invalid latex actually fail? sample
out["sample_invalid_fails"] = resources.equation_vector(r"\frac{1", QColor("#fff")) is None
print(json.dumps(out))
