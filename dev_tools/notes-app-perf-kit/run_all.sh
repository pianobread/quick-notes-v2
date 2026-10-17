#!/usr/bin/env bash
# Runs every measurement; prints JSON lines. Each scenario is its own process.
set -e
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$KIT/harness"
python3 h1_startup.py 2>&1 | grep '^\[\['
for w in equation_visual equation_text settings data; do for v in asis fixed; do python3 h2_dialogs.py $w $v 50 2>&1 | grep '^{'; done; done
python3 h3_caches.py 2>&1 | grep '^{'
for d in 96 144 192 288; do python3 h3b_imgdpi.py $d 2>&1 | grep '^{'; done
python3 h4_pictures.py 2>&1 | grep '^{'
python3 h5_scale.py 2>&1 | grep '^{'
python3 h6_refresh.py 2>&1 | grep '^{'
for s in startup open_note_cold open_note_warm typing_autosave eq_dialog_visual eq_dialog_latex library_5000; do python3 h7_cpu.py $s wall 2>&1 | grep '^RESULT'; python3 h7_cpu.py $s prof 2>&1 | grep '^RESULT'; done
python3 h8_idle.py 2>&1 | grep '^RESULT'
