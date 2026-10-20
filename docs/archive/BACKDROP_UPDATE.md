> **Archived note, not maintained:** Acrylic/Mica update (18 Oct); see detailed/ui.md section 4.

# Acrylic / Mica update

Copy these files over the project (same paths); `utils/win_compositor.py` is replaced by
`utils/win_backdrop.py` and can be deleted.

Test it first with `python dev_tools/backdrop_spike.py` (keys 1-5). Then run the app and set
Settings > Background style to acrylic or mica. Logs: look for "Window backdrop" lines.

What changed
- Acrylic: accent-policy acrylic on the translucent window (the old code asked DWM for its own
  acrylic first, DWM said OK, drew only a border, and the working path never ran).
- Mica: DWM backdrop on a normal (non-translucent) window with the frame extended.
- Opacity is now the background alpha only (no setWindowOpacity): text no longer fades.
- Editor and note list are transparent so the effect shows behind the text.
- Settings: "Backdrop tint" (Acrylic), styles listed only if this Windows supports them, and the
  OK handler no longer drops fields it does not know about.
- Also (not finished, harmless): collapsible Favorites / All symbols headers, new settings fields
  for the equation window, ui/themed_dialog.py (unused yet).
