> **Archived note, not maintained:** handoff after update 3 (19 Oct); open items were re-verified in project/open-issues.md.

# Quick Notes: handoff (after update 3)

Tests: `QT_QPA_PLATFORM=offscreen python -m pytest` -> 560 passed, 140 skipped. The pytest process
segfaults at exit under offscreen Qt; this also happens on the original zip (not caused by this work).

## Not done / open
- Mica (left broken on purpose). Equation window and main window go opaque black if Mica is chosen.
- Settings options that need new app features: start with Windows, start hidden, always on top,
  hide on focus loss, line spacing, max text width. Not added.
- Settings "Data & backup" page only opens the Data window (no last-backup time).
- Data dialog is still modal. Paste of LaTeX into the visual equation field strips delimiters only.
- Nothing was run on Windows: global hotkeys, Acrylic, real clipboard targets (Word, Slack, ChatGPT),
  multi-monitor position restore.
- The plan doc was not updated.

## Check on Windows
1. Ctrl+Alt+P with equation window + Settings open: all hide, all return, note not deleted.
2. Copy a note with equations into Word/Slack/Notepad/ChatGPT; paste LaTeX from a chat app.
3. Acrylic opacity slider; drag-resize the note window, restart, size and position restored.
