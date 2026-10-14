"""WYSIWYG (structural) equation editor on top of RaTeX's layout tree."""
from .layout import LayoutDoc, LayoutNode, LayoutError, parse_layout
from .model import EditorModel

__all__ = ["EditorModel", "LayoutDoc", "LayoutNode", "LayoutError", "parse_layout",
           "WysiwygEquationEditor"]


def __getattr__(name):  # Qt is imported lazily so the core stays importable without it
    if name == "WysiwygEquationEditor":
        from .widget import WysiwygEquationEditor
        return WysiwygEquationEditor
    raise AttributeError(name)
