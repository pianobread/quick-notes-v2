#!/usr/bin/env bash
# One-time setup: Python deps only. No Rust needed (the engine is prebuilt in lib/).
# usage: source setup.sh /path/to/notes-app
set -e
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export QN_APP="${1:-$KIT/../notes-app}"
export QUICK_NOTES_RATEX_DLL="$KIT/lib/libquick_notes_ratex_bridge.so"
export QT_QPA_PLATFORM=offscreen
pip install --break-system-packages -q -r "$KIT/requirements.txt" 2>&1 | tail -2 || true
( cd "$KIT/lib" && sha256sum -c libquick_notes_ratex_bridge.so.sha256 )
echo "QN_APP=$QN_APP"; echo "engine=$QUICK_NOTES_RATEX_DLL"
