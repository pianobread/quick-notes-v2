from common import *
import json
from PySide6.QtWidgets import QApplication
qapp = QApplication(sys.argv)
from equations import resources
dpi=int(sys.argv[1]); gc.collect(); r0=rss_mb()
for i in range(512):
    resources.render_equation_image(rf"\frac{{{i}x^2+\sqrt{{{i}}}}}{{\sum_{{k=0}}^{{n}} k^{i%7}}} + \int_0^{i+1} e^{{-t^2}}dt", font_size=16.0, dpi=dpi)
gc.collect()
s=[im.sizeInBytes() for im in resources._image_cache._store.values()]
print(json.dumps({"dpi":dpi,"rss_MB":round(rss_mb()-r0,1),"qimage_MB":round(sum(s)/1048576,1),"avg_KB":round(sum(s)/len(s)/1024,1)}))
