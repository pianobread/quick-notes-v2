# Note classifier (prototype): brief

Experimental, off by default. Labels each block of the open note (definition, key point, action, question, example, warning) and tints it. Paint only: it never changes the stored note, `plain_text`, undo or history.

- `classify/` (Qt-free): `BlockInfo`, `features.py` (the one feature implementation), `rules.py`, `engine.py` (`RulesEngine`, `CachedClassifier`), `cache.py`, `markup.py` (label-file builder).
- `ui/classifier_adapter.py`: `QTextBlock` to `BlockInfo` (must stay in parity with `markup.py`; a test checks it).
- `ui/classifier_overlay.py`: debounced refresh, `ExtraSelection`s, tooltip, contrast-safe tint. Owned by `NoteEditor` (`editor.classifier_overlay`); `NoteEditor.set_extra_selections_for(name, ...)` composes selection sources.
- Settings: `classifier_enabled`, `classifier_labels`, `classifier_engine`, `shortcut_toggle_highlights` (Ctrl+Shift+H).
- Not built yet: model engine, feedback capture, per-label modes. Plan: `docs/plans/note-classifier-prototype.md`; log: `docs/progress/note-classifier-progress.md`.
