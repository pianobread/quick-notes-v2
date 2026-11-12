# -*- mode: python ; coding: utf-8 -*-
# Portable PyInstaller spec for the installed (one-folder) Quick Notes build.
#   pyinstaller packaging/QuickNotes.spec --noconfirm   ->   dist/QuickNotes/QuickNotes[.exe]
# See packaging/README.md. No absolute paths: everything is relative to this file.
import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.path.join(SPECPATH, os.pardir))

datas = []
binaries = []
hiddenimports = []

# PDF export (typst ships a compiled extension and data files).
tmp_ret = collect_all('typst')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# Icons are small and belong to the app, so they are bundled. The native DLL, the web host and the web
# editor are deliberately NOT bundled: the installer downloads them as separate components into
# <install>/resources so the updater can replace them without replacing the app.
icons = os.path.join(ROOT, 'resources', 'icons')
if os.path.isdir(icons):
    datas.append((icons, os.path.join('resources', 'icons')))

# The application icon (window, tray, taskbar) is bundled for the same reason: small, belongs to the app.
# The .ico is also embedded in QuickNotes.exe itself (EXE(icon=...) below) for Explorer and shortcuts.
app_icon_dir = os.path.join(ROOT, 'resources', 'app-icon')
if os.path.isdir(app_icon_dir):
    datas.append((app_icon_dir, os.path.join('resources', 'app-icon')))
app_icon_ico = os.path.join(app_icon_dir, 'quick-notes.ico')
exe_icon = app_icon_ico if os.path.isfile(app_icon_ico) else None

# Written by CI (dev_tools/make_release.py stamp); absent in a plain checkout.
stamp = os.path.join(ROOT, 'build_info.json')
if os.path.isfile(stamp):
    datas.append((stamp, '.'))

a = Analysis(
    [os.path.join(ROOT, 'main.py')],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='QuickNotes',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=exe_icon,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='QuickNotes',
)
