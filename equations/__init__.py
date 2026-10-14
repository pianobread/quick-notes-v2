"""Equation subsystem: a basic editor and an advanced (visual) editor
that both converge on LaTeX, rendered by a single shared RaTeX engine.

This is the architecture described in the Quick Notes equation
implementation plan:

    Basic editor  --\\
                      +--> LaTeX (canonical representation) --> RaTeX --> SVG / PDF
    Advanced editor -/

Modules:
    model            equation:// resource URIs -- persistence (plan section 4, 16)
    latex            basic-syntax -> LaTeX conversion (plan section 5)
    ratex_bridge     resident native RaTeX DLL via ctypes (plan section 3, 13, 17)
    renderer         str (LaTeX) -> SVG / PDF -- the RaTeX abstraction boundary (section 19)
    resources        LaTeX -> QImage for the note editor, with caching (section 7, 8)
    cache            small in-memory LRU cache used by resources.py (section 8)
    basic_editor     conversion/validation used by the basic editor UI (section 5)
    advanced_editor  advanced<->basic conversion check (section 15)
    wysiwyg          the advanced editor: structural in-place editing on RaTeX's layout tree
    pdf_export       infrastructure for the *future* PDF exporter (section 9, 10)

Nothing in this package imports from ``ui`` -- it has no idea a QTextEdit
exists (``resources.py`` is the one exception, since turning an equation
into something a QTextDocument can display is unavoidably Qt-flavoured,
but it still knows nothing about the editor widget itself).
"""
