# Native RichEdit graphical math prototype

This is an isolated Windows prototype. It does not import or modify the Quick Notes equation editor.

## Run

From the repository root:

```powershell
.\.venv\Scripts\python.exe prototypes\native_richedit_math\main.py
```

For a fresh environment, install `PySide6` into a virtual environment first. The system component `C:\Windows\System32\msftedit.dll` is required.

## TOM path

The program creates the documented `RICHEDIT50W` Rich Edit 4.1 class, then follows the documented COM path:

1. `EM_GETOLEINTERFACE` obtains `IRichEditOle`.
2. `QueryInterface` obtains `ITextDocument2` (`c241f5e0-7206-11d8-a2c7-00a0d1d6c6b3`).
3. `ITextDocument2.Range2` obtains an `ITextRange2` (`c241f5e2-7206-11d8-a2c7-00a0d1d6c6b3`) covering the story.
4. `ITextRange.SetText(tex)` inserts linear TeX. Although `ITextRange2.SetText2` is documented, this Windows Rich Edit 4.1 build returns `E_NOTIMPL` for it.
5. `ITextDocument2.SetProperty(tomDocMathBuild, ...)` enables TeX math build mode.
6. `BuildUpMath(...)` builds editable math.
7. Export currently uses inherited `ITextRange.GetText`, because this installed Rich Edit build crashes inside the `ITextRange2.GetText2` call path. The returned string is the control's linear text/object representation and is deliberately shown without normalization.

The TOM2 interface IDs and vtable offsets come from the Windows TOM IDL inheritance order. This prototype intentionally does not normalize matrix, cases, or other dialect differences for RaTeX.

## Manual acceptance test

Load each sample, click inside it, use arrows, Tab, Backspace/Delete, and type into numerator/denominator, radical, scripts, limits, matrix cells, or case branches. Export after editing and compare the printed string. For the important structural test, start with `\frac{a^2+b}{\sqrt{x+1}}`, change both numerator and denominator, and export it.

The diagnostics button prints measured startup-to-window time, the Python PID, and its Windows `tasklist` row. Use Task Manager to record working set and total process count. No child process is intentionally spawned.

## Report status

The executable prototype and documented API route are included here. Interactive acceptance, returned TeX dialect, focus behavior, and memory measurements must be recorded by running it on the target Windows machine; this report does not fabricate those observations. Do not integrate it into Quick Notes until the acceptance checklist has passed.