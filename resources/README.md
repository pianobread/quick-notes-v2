# resources/

Empty by default. Quick Notes uses a standard Qt icon out of the box
(via `QStyle.standardIcon`) so it doesn't need to ship one, keeping
Pillow/image-asset handling out of the dependency list entirely (spec
section 12: "Pillow only if image handling actually requires it").

If you'd like a custom application icon:

1. Drop a `.ico` file here, e.g. `resources/icon.ico`.
2. In `app/application.py`, replace the `QStyle.standardIcon(...)` line
   with `QIcon(str(Path(__file__).parent.parent / "resources" / "icon.ico"))`.
3. If packaging with PyInstaller, add `--icon resources/icon.ico` to the
   build command (see the main README's packaging section).
