import os, sys, gc, re, json, tempfile
from pathlib import Path
KIT = Path(__file__).resolve().parent.parent
# Path to the notes-app project root (the folder containing main.py).
APP = os.environ.get("QN_APP") or str(KIT.parent / "notes-app")
SO = os.environ.get("QUICK_NOTES_RATEX_DLL") or str(KIT / "lib" / "libquick_notes_ratex_bridge.so")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QUICK_NOTES_RATEX_DLL"] = SO
os.environ.setdefault("QUICKNOTES_DATA_DIR", tempfile.mkdtemp(prefix="qn_profile_"))
sys.path.insert(0, APP)

def rss_mb():
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576

def smaps_by_lib():
    out = {}; cur = None
    with open("/proc/self/smaps") as f:
        for line in f:
            if re.match(r"^[0-9a-f]+-[0-9a-f]+ ", line):
                parts = line.split(None, 5); cur = parts[5].strip() if len(parts) > 5 else "[anon]"
            elif line.startswith("Rss:"):
                out[cur] = out.get(cur, 0) + int(line.split()[1]) / 1024
    return out
