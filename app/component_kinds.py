"""The kinds of web component a note can hold (chemistry diagram, flowchart / mind map).

A kind is data, not code: what differs between one editor and the next. Everything else (opening the
editor window, storing the result, drawing missing pictures, export) is shared by
``app/web_components.py::WebComponentController``.

Adding a kind = a ``webhost/<type>.py`` (manifest mapping), one ``ComponentKind`` below added to
``KINDS``, and an insert-menu entry in ``ui/editor_toolbar.py``.
"""
from __future__ import annotations

import dataclasses
from typing import Callable, Dict

from webhost import chemistry, diagram


@dataclasses.dataclass(frozen=True)
class ComponentKind:
    """What differs between kinds of web component. Everything else is shared."""

    component: str            # the page's ``?component=`` and the host's ``open`` / ``render`` name
    manifest_type: str        # the manifest ``type``
    title: str                # the editor window's title
    editor_name: str          # how messages call the editor ("the chemistry editor")
    text_label: str           # the context menu's "Copy as" text entry ("SMILES")
    manifest_parts: Callable  # EditorResult -> ComponentService.create_manifest arguments


CHEMISTRY = ComponentKind(
    component=chemistry.COMPONENT, manifest_type=chemistry.MANIFEST_TYPE, title="Chemistry diagram",
    editor_name="chemistry editor", text_label="Text (SMILES)", manifest_parts=chemistry.manifest_parts,
)
DIAGRAM = ComponentKind(
    component=diagram.COMPONENT, manifest_type=diagram.MANIFEST_TYPE, title="Flowchart / mind map",
    editor_name="diagram editor", text_label="Text (outline)", manifest_parts=diagram.manifest_parts,
)
#: By manifest ``type``. A note holding a type that is not here shows the placeholder and is never touched.
KINDS: Dict[str, ComponentKind] = {k.manifest_type: k for k in (CHEMISTRY, DIAGRAM)}
