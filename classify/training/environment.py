"""Which optional packages the training flow needs and whether this build has them.

The app itself does not need them (the highlights fall back to simple rules), so the
installer's requirements do not list them. Importing the training screens without them
raises ``ModuleNotFoundError``; the Settings button checks here first and says what to do."""
from __future__ import annotations

import importlib.util
from typing import List

from utils import optional_python

#: pip name -> module name
REQUIRED = (("numpy", "numpy"), ("onnxruntime", "onnxruntime"), ("tokenizers", "tokenizers"))


def missing_packages() -> List[str]:
    optional_python.activate()      # the optional "Highlight training" component, when it is installed
    out = []
    for pip_name, module in REQUIRED:
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            out.append(pip_name)
    return out


def explain(missing: List[str]) -> str:
    names = ", ".join(missing)
    return (f"Training needs {names}, which are part of the optional \"Highlight training\" component and are not "
            "installed. Open the Quick Notes updater and tick Highlight training, then try again. "
            f"Running from source: pip install {' '.join(missing)}.")
