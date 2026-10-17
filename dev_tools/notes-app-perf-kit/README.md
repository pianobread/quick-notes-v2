# notes-app perf kit

Everything needed to run the Quick Notes memory/CPU measurements on Linux **without installing Rust**.

## Contents
- `lib/libquick_notes_ratex_bridge.so`: prebuilt RaTeX bridge (Linux x86_64) so the real equation engine runs. SHA-256 in `lib/*.sha256`.
- `harness/`: measurement scripts (see table). `common.py` finds the app via `QN_APP`.
- `setup.sh`, `run_all.sh`, `requirements.txt`.

## Use
```bash
tar xzf notes-app-perf-kit.tgz          # next to your unzipped notes-app/ folder
source notes-app-perf-kit/setup.sh /path/to/notes-app
bash notes-app-perf-kit/run_all.sh
```
For pytest against the real engine:
`cd notes-app && QT_QPA_PLATFORM=offscreen QUICK_NOTES_RATEX_DLL=<kit>/lib/libquick_notes_ratex_bridge.so python3 -m pytest tests -q`
(2 tests in `test_equation_ratex_bridge.py` fail only because they assert the Windows DLL name and the non-Windows guard; expected with the override.)

## Versions used
Python 3.13.16 · PySide6 6.12.0 · typst (Python pkg) 0.15.0 · pytest 9.1.1 · pypdf 5.9.0 · psutil 7.2.2
Ubuntu, glibc 2.39, x86_64. The .so links only libc, libm, libgcc_s (glibc >= 2.34 should load it).
If PySide6 fails to import on a minimal image: `apt-get install -y libgl1 libegl1 libxkbcommon0 libfontconfig1 libdbus-1-3`.

## How the .so was built (only if you must rebuild)
Source: `notes-app/native/ratex_bridge` (bridge 0.2.0, RaTeX crates 0.1.14 + `ratex-fork.patch`).
```
python3 vendor_ratex.py                       # downloads 2 crates from static.crates.io, applies patch
RUSTUP_TOOLCHAIN=stable cargo build --release # rustc 1.97.0 here; ~2 min on 2 cores
```
Output: `target/release/libquick_notes_ratex_bridge.so` (exports ratex_render_svg, ratex_render_pdf, ratex_layout_json, ratex_last_error, ratex_free_buffer).
Rebuild when anything under `native/ratex_bridge/src` or the patch changes; otherwise reuse this file. It is NOT the Windows DLL.

## Scripts
| script | measures |
|---|---|
| h1_startup | RSS by startup stage and by mapped library |
| h2_dialogs `<which> <asis\|fixed> <N>` | dialog open/close leak (equation_visual, equation_text, settings, data) |
| h3_caches, h3b_imgdpi | cache sizes; preview cache at 96/144/192/288 dpi |
| h4_pictures | inline photo cache, autosave cost with big notes |
| h5_scale, h6_refresh | 5,000-note list, refresh growth, heavy-note autosave |
| h7_cpu `<scenario> <wall\|prof>` | CPU per subsystem (cProfile attribution) |
| h8_idle | idle CPU, window shown vs hidden |

Notes: numbers are headless-Qt on Linux; compare growth per action, not absolute baselines, with Windows.
Each run uses a throwaway data folder (QUICKNOTES_DATA_DIR); your real notes are never touched.
