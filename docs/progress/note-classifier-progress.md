# Note classifier prototype: progress log

Companion to `docs/plans/note-classifier-prototype.md`. Branch `feature/note-classifier`, started 15 Nov 2026 from `main` at `87f6bc9`. Nothing is pushed: patches are handed to the owner.

Covers Phase 0, Phase 1 and Phase 2 (rules engine and overlay), and Phase 3a (labelling inside a sentence, 16 Nov). Whole-block model engine, feedback capture (4) and judging (5) are not started.

## Phase 0: answers to plan section 11 (against `87f6bc9`)

1. **Editor base class / extra selections.** `NoteEditor(TableMixin, ComponentMixin, EquationClipboardMixin, LiveEquationMixin, QTextEdit)` in `ui/editor.py`. `setExtraSelections` was **not used anywhere** in the app (grep of all non-test code), so there was no list to clobber. Added one composer, `NoteEditor.set_extra_selections_for(name, selections)`, so search or equation outlines can join later without overwriting each other.
2. **Checkboxes, lists, headings.** A checkbox is plain text: `NoteEditor.insert_checkbox` inserts `☐ ` (U+2610); clicking toggles to `☑` (U+2611) (`_maybe_toggle_checkbox`). It is not a list. Bullets are real `QTextList`s. A heading is not a block format: `set_heading` merges a char format of **20 / 16 / 14 pt, bold** for levels 1 to 3 over the block. `ui/classifier_adapter.py` therefore detects a heading as "at least 95 % bold and larger than the default font", level by those absolute sizes.
3. **Inline objects.** Equations, pictures and diagrams appear as U+FFFC in `QTextBlock.text()` (`NoteEditor._OBJECT_CHAR`). No other placeholder was found. The cleaner (`classify/text.py`) strips U+FFFC and the checkbox glyphs.
4. **Change signal.** `document().contentsChanged` is used (fires on content and format changes, not on selection changes). `NoteEditor.textChanged` is already wired to `content_changed`/autosave and is left alone. **Not verified:** whether a live equation edit changes the document (the overlay is tolerant either way: results are cached per block content).
5. **Dependencies.** `numpy` is not in `requirements.txt`; the Phase 1/2 code imports it only in `classify/encoder.py` (the test fake), which nothing in the app imports. `onnxruntime` and `tokenizers` are not present (needed from Phase 3). Packaging of `classify/` in the PyInstaller spec was **not checked**.
6. **Palette helpers.** `app/palette.py`: `parse_color`, `contrast`, `ensure_contrast`, `luminance`, `derive_palette`. The main window already pushes `bg` and `fg` to the editor from `apply_settings` (that is the theme-change path), so the overlay gets colours the same way (`classifier_overlay.set_colors`).
7. **Worker pattern.** `ui/data_dialog.py::_Job` (a `QObject`, no parent, kept in module-level `_ACTIVE_JOBS`). Not needed yet: the rules engine runs on the UI thread (see below). The model path in Phase 3 should reuse it.
8. **Profile folder.** `utils/paths.py` has `_sub(name)` helpers per profile. No `classifier/` folder was added yet (Phase 4).
9. **Settings pages.** `Settings` dataclass + `clamped()` in `app/settings.py`, rows in `app/settings_schema.py` (`Field(...)`, categories incl. Editor and Shortcuts).
10. **Headless editor tests.** Yes: `NoteEditor()` can be built under `QT_QPA_PLATFORM=offscreen` with a module-level `QApplication` fixture (pattern of `tests/test_appearance_system.py`).

### Baseline

Full suite on Linux offscreen before any change: it stops at `tests/test_tables.py::test_pdf_of_a_full_width_even_table_is_as_before`, which **fails on untouched `main`** too (a Typst output difference; unrelated to this work). The README's recorded baseline (592 passed) is older than the current tree.

## Phase 1: `classify/` core

Qt-free package. `types.py` (`BlockInfo`, `LabelResult`, labels), `text.py` (cleaning, Latin check), `features.py` (feature set **v2**, 12 features, one implementation), `markup.py` (label-file builder), `rules.py`, `cache.py` (byte-bounded LRU, content keys), `engine.py` (`Classifier` protocol, `RulesEngine`, `CachedClassifier`), `encoder.py` (`Encoder` protocol, `FakeEncoder`).

- **Rules.** First written fresh (0.703 macro F1 on the seed set), then widened using the kit's own patterns and the seed-set misses: action verbs, assigned tasks, "example" wording (which now beats "definition"), key words and bold-anywhere as key, "was/were" and "used to" definitions. Seed set (268 lines, written with obvious wording cues): **0.843** macro F1 against the kit rules' **0.818** (reproduced exactly with `rules_eval.py`). Key (R 0.49) and example (R 0.57) recall stay low because many seed "key" lines are plain statements; the seed set says little about real notes, so judge on real notes (Round 0).
- Cache keys use text plus format features; position features are dropped for engines that do not use them (rules), so inserting a line above never recomputes the rest.

### Benchmark kit in the repo

`dev_tools/classifier_bench/` holds the kit as supplied (the owner removed their private notes; `data/mine.txt` and feedback files are gitignored, as are `results/` and `.cache/`). Additions: `bench.py --features shared` uses `classify.features` v2 through the markup builder (default stays the original 10 features so old numbers still compare); `rules_eval.py` compares the kit's rules with `classify/rules.py`. `test_bench.py` passes; a tfidf smoke run with `--features shared` works. Not done: `--rule-feats`, `--encoders onnx:<dir>` (Phase 3).

## Phase 2: overlay on rules

- `ui/classifier_adapter.py`: `QTextBlock` to `BlockInfo`. Checkbox implies list item in both builders (parity).
- `ui/classifier_overlay.py`: `ClassifierOverlay` produces full-width `ExtraSelection`s only. 800 ms debounce, tint weakened until the note text keeps 4.5:1 contrast, tooltip with the label name, any exception turns highlights off for the session and logs once.
- Settings: `classifier_enabled` (default **off**), `classifier_labels` (comma list, no UI row yet), `classifier_engine` (`auto`/`rules`/`model`; today every value uses rules). Shortcut `shortcut_toggle_highlights` default `Ctrl+Shift+H` (empty disables). Settings row for the toggle and engine under Editor; shortcut row under Shortcuts.

### Deviations from the plan (all small)

- **Rules run on the UI thread**, not a worker: measured 41 ms for 2,000 blocks (Linux offscreen). The model engine in Phase 3 goes through a worker job.
- **The toggle shortcut is created in `ui/main_window.py`** next to the existing local shortcuts (backdrop, search) rather than in `QuickNotesApp`, because that is where those live. Settings application also runs through `MainWindow.apply_settings`.
- The debug-mode score tooltip is not built (Phase 4).

### Tests

`tests/test_classify_core.py` (18) and `tests/test_classifier_overlay.py` (21), all passing. Includes the **parity test** (same notes built by the Qt builder and the markup builder give identical feature vectors), "overlay changes nothing" (HTML, plain text, modified flag, undo stack, document revision, no `content_changed`), composition with another selection, failure handling, tint contrast across five themes, 2,000-block timing, settings clamping and schema rows.

**Mutation checks** (each makes exactly one new test fail, then reverted): drop the contrast loop; make the Qt builder ignore bullets; make the cache key ignore the position flag; replace the composer with a direct `setExtraSelections`; stop catching engine exceptions.

### Not verified

- Windows: nothing was run there (theme contrast by eye, typing feel, Acrylic/Mica backdrops under the tint).
- Quality of the rules on real notes; no benchmark was run.
- Typing-time latency with very large notes beyond the 2,000-block timing.
- That `classify/` is included by the packaged build.

### Next

Owner: Round 0 judging with `classifier_enabled` on, and P0b (re-label a sample). Then Phase 3 needs the benchmark kit and the owner's Windows runs.

## Phase 3a: labelling inside a sentence (16 Nov 2026)

Design, results and decisions: `docs/plans/note-classifier-span-model.md`. Commit `aa74e9d`.

- **Added (Qt-free, `classify/`):** `segment.py`, `span_markup.py`, `span_rules.py`, `spans.py`, `token_encoder.py`, `span_head.py`, `span_engine.py`, `model_folder.py`; `text.clean_text_mapped`; `Span`, `BlockInfo.bold_ranges`, `LabelResult.spans`; bold ranges in the cache key.
- **UI:** the adapter produces bold ranges; the overlay paints character ranges mapped back through the cleaner, keeps refreshing while the model catches up, and the tooltip depends on the pointer. Setting `classifier_engine` gains `blocks` (the old whole-block tint). `auto` and `rules` now paint clauses.
- **Dev tools (`dev_tools/classifier/`):** `span_eval.py`, `span_train.py`, `train_span_head.py`, `import_span_labels.py`; data `spans.txt` (180 blocks, written by Claude).
- **Tests:** `tests/test_classify_spans.py` (42), `tests/test_span_import.py` (4), 8 overlay tests added. 90 classifier tests pass on Linux offscreen. Mutation checks, each failing a test: bold ranges out of the cache key, caching results that still wait for the model, no fallback on encoder failure, painting without the offset map, no question split, no continuation inheritance, `allow_pickle=True`. Three of these first survived (test premises too weak) and the tests were strengthened.
- **Not run:** the full suite (stopped by the owner; CI runs it), anything on Windows.
- **Deviation:** encoding runs on the UI thread in 48-block slices rather than a worker job (see the design doc, section 6).
- **Test premises I got wrong while writing:** a trailing full stop is excluded from spans; two spans separated by a space merge; "Return ..." is not a rule verb. None was a code bug.

## Phase 3b: train the highlight model from your own notes (17 Nov 2026)

Settings, Editor, "Train highlights..." opens `ui/training_dialog.py`. Flow: choose notes and a teacher, review its suggestions with the keyboard, train, compare, install only if better.

- **Added (Qt-free, `classify/training/`):** `proposals.py` (a proposal = one stretch of one block with its label and second guess; id from note, text and range; review order that alternates labels and puts unsure ones first), `teachers.py` (any span engine, or a language model behind an OpenAI-style endpoint), `dataset.py` (append-only `review.jsonl`, examples, held-out split), `session.py` (the keys, undo), `fitting.py`, `evaluation.py`, `pipeline.py`, `registry.py`. `classify/span_fit.py` is `fit_mil` moved out of `dev_tools` and given a `mask`; the dev scripts re-export it.
- **Other changes:** `SpanEngine.span_label_scores` (second guess for one stretch); `model_folder` and the registry no longer import numpy at module load; the overlay gets `reload_model`; `main_window` resolves the model through `registry.resolve_model_dir` (environment override, then the installed model, then the bundled one); `utils.paths.get_classifier_dir`.
- **Files, all under `<profile>/classifier/`:** `review.jsonl` (your decisions with note text and neighbouring blocks: private), `models/<id>/` (one complete model folder per candidate), `active.json` (pointer plus previous, for rollback), `training_prefs.json` (teacher choices, never the key).
- **Decisions.** Only labels the user judged are learned from (mask): a label never shown for a block is unknown, not "no". One note in five (stable hash of the note's uuid) is never trained on and decides the comparison. Thresholds come from out-of-fold predictions on the training notes, so they are not tuned on the test notes. A label with fewer than 5 accepted stays with the rules. The new model is installable only if, on held-out notes, average precision over the labels with at least 5 accepted and 5 turned-down examples is better by 0.02 and no label drops by more than 0.05. With too little held-out data it never installs. The dialog has no "install anyway". The LLM teacher refuses a non-local address unless the user ticks the box, never follows redirects, and the prompt treats the notes as data.
- **Tests:** `test_training_core.py` (45), `test_training_fit.py` (29), `test_training_dialog.py` (15). Classifier suites 182 pass; the full suite 1893 passed, 357 skipped. Mutation checks, each failing a test: install without the margin; ignore a label that got worse; train on test notes; unjudged labels as negatives (first survived, test added); remote LLM allowed silently; dialog installing a worse model; undo not written; decided snippets asked again; install without the integrity check; mask ignored.
- **Failing before my change too:** `tests/test_tables.py::test_pdf_of_a_full_width_even_table_is_as_before` (Typst output), unrelated.

### Not verified

- Anything on Windows, and any real encoder: tests use the fake encoder and a fake HTTP transport. No real language model server was contacted.
- That the dialog feels right with hundreds of notes (note blocks are built on the UI thread, 8 notes per tick).
- Whether a large-encoder model folder (for example an embedding model) can be exported with the current `dev_tools/classifier` scripts; the dialog loads any folder `load_span_engine` accepts.
- That a trained model beats the bundled one on real notes: that depends on the owner's reviews.

### Next

Owner: review 100 to 200 snippets across several notes, train, read the comparison table. Then decide the margins (0.02 and 0.05) from a real run.

## Phase 3c: the ML libraries as an optional pack (17 Nov 2026)

The installed app crashed opening the training screen because numpy, onnxruntime and tokenizers are not in the freeze. They are now an optional download, the same way the chemistry editor is.

- **Pack `ml`** (group `training`, not required, off by default, `installTo resources/ml`, mode `folder`). A new CI unit `ml` runs `pip install --no-deps --only-binary=:all: --target ml-site -r packaging/ml-requirements.txt` on Python 3.12.10 / Windows (the frozen app's interpreter), writes `ml.json` (`make_release.py ml-marker`: Python tag, platform, versions), imports the three from the folder in isolated mode as a smoke test, and uploads `ml-site`. Pins are in `packaging/ml-requirements.txt`; `pip download --platform win_amd64 --python-version 3.12` resolved them (numpy 2.5.5, onnxruntime 1.32.0, tokenizers 0.23.3, plus flatbuffers, protobuf, packaging). The unit's key is that file only, so the pack is rebuilt only when it changes.
- **App side** (`utils/optional_python.py`, no Qt): `activate()` appends `resources/ml` (or `QUICKNOTES_ML_DIR`) to the END of `sys.path`, only when `ml.json` names this Python and platform; a pack built for another Python is ignored. Called at startup in `main.py` (so the span model works) and by `classify/training/environment.missing_packages()`. `--diagnose` reports `ml_pack`. `QuickNotes.spec` excludes the three so the freeze never contains them.
- **Without the pack** nothing changes: highlights use the rules, and Train highlights says to tick "Highlight training" in the updater.
- **Tests:** `tests/test_optional_python.py` (11), `test_make_release.py` updated (58 pass), the sample manifest regenerated, and `setup/tests/.../UnitTests.cs` expects the new pack.
- **Not verified:** CI run of the new job; the `ml` pack installing through the C# installer/updater (no dotnet here; the engine treats `installTo` and `folder` mode generically); numpy/onnxruntime actually importing from `resources/ml` inside the frozen Windows exe (the CI smoke test covers the plain interpreter, not the frozen one; `--diagnose` shows what the exe found); the C# test edit was not compiled.
- **Next:** after the next CI build, install with "Highlight training" ticked, run `QuickNotes.exe --diagnose out.json`, check `ml_pack`, then open Train highlights.

## Phase 3d: a way to get a first model (17 Nov 2026)

The repo has no encoder model (`resources/models/` is gitignored and was never filled), so the training screen had nothing to build on and the highlights had only the rules.

- **`dev_tools/classifier/make_starter_model.py`**: downloads `Xenova/all-MiniLM-L6-v2` (int8 ONNX `onnx/model_quantized.onnx` and `tokenizer.json`, about 23 MB) from Hugging Face into `dev_tools/classifier/.cache`, trains the word head on `classifier_bench/data/notes.txt` and `spans.txt` with `train_span_head.py`, registers it as `<profile>/classifier/models/starter-<id>/` (manifest with file sizes) and makes it active. Options: `--model/--tokenizer` for your own files, `--no-install`, `--out`, `--classifier-dir`. It records the SHA-256 of the downloaded files in the manifest (`source`) but does not check them against a pinned value, because I could not reach Hugging Face from here to read them.
- The Train highlights screen now says "No model yet ... run make_starter_model.py" when there is neither an installed nor a bundled model, and the training error names the script.
- **Tests:** `tests/test_starter_model.py` (4) builds a real toy ONNX encoder and a vocab, runs the whole script, then loads the result with `load_span_engine`, checks `resolve_model_dir` and that the training pipeline's encoder loader accepts it.
- **Not verified:** the download itself (file names in that repository are from memory), the real MiniLM output with the head trained on 180 blocks (quality unknown), anything on Windows.

## Phase 3e: the starting model through the updater (18 Nov 2026)

Until now the model had to be made by hand (`make_starter_model.py`, which downloads from Hugging Face and writes into one profile). It now ships like the `ml` libraries: a pack the updater installs, in the same group, so ticking **Highlight training** sets up everything and no script is run.

- **Pack `model`** (group `training`, not required, `installTo resources/models/note-classifier`, mode `folder`, hash by source). The folder is a small encoder, its tokenizer, `span_head.npz` and a manifest that lists every file with its size. It is the app's *bundled* model path, so `resolve_model_dir` already finds it; a model the user trains lives in the profile and still wins. Because the engine replaces a `folder` pack as a whole, an update never touches the profile.
- **Built in CI** by a new `model` job (Ubuntu, Python 3.12, the `ml` pack's pinned libraries): `dev_tools/classifier/build_model_pack.py` fetches the encoder named in `dev_tools/classifier/model-sources.json`, trains the head on `classifier_bench/data` (training moved out of `make_starter_model.py` into `train_folder`, which both scripts use), writes the manifest, then **loads the result and classifies a sentence**; only a folder that passes is moved to `--out`. A second step re-checks the folder from disk with `--verify`.
- **Pins.** A `sha256` in `model-sources.json` is enforced (a mismatching download is deleted and the build fails; a cached file that stops matching is fetched again). Without one the build runs but prints a `::warning::` with the hash to paste in, and records the hashes in the manifest's `source`. `--require-pins` makes that an error. **Both are unpinned today** because I could not reach Hugging Face to read them (see below).
- **Existing users.** A group is installed and updated together, so anyone who already has `ml` gets `model` on their next update; nobody who never ticked Highlight training gets either. New C# test `An_installed_training_library_pack_brings_the_model_with_it_and_nobody_else_gets_either`.
- **CI gap found and fixed.** `classify/` was in neither the app unit's nor the Python tests' inputs, so a push that changed only the classifier would have built no app and run no tests. It is now in `APP_SOURCES` (and in the model's inputs). The sources file sits in `dev_tools/classifier/`, not `packaging/`, so editing a pin rebuilds the model and the tests but not the Windows app.
- **App text.** The training screen and the "no model to build on" error now say to open the updater and tick Highlight training; the script is named only as the from-source route.
- **Tests:** `tests/test_build_model_pack.py` (13, toy ONNX encoder, no network): complete folder that loads and is found by `resolve_model_dir`, byte-identical output for identical inputs, nothing written when verification fails, an existing output folder refused and left alone, damaged or wrong-size folder rejected by `--verify`, every pin rule, validation of the sources file. `test_make_release.py` gains the model pack and three plan tests plus a hash-scoping test; the committed sample manifest was regenerated. **Mutation checks**, each failing a test and then reverted: pin not enforced; stale cached file kept; `--verify` skipping the manifest check; output published before verification; existing output overwritten; `--require-pins` ignored; hash format not validated; `classify` left out of the app inputs; model pack outside its group; model pack installing to the wrong folder; model inputs without `classify`.

### Not verified

- **The CI `model` job has not run.** Hugging Face is unreachable from my sandbox, so I never downloaded the real encoder: the file names in `model-sources.json` (`onnx/model_quantized.onnx`, `tokenizer.json` of `Xenova/all-MiniLM-L6-v2`) are the ones `make_starter_model.py` already used, from memory. If a name is wrong, the first CI run fails at the download with the URL in the message.
- **No hash is pinned yet.** After the first green build, copy the two `sha256` values from its log into `model-sources.json`. Until then a changed upstream file would be accepted.
- **The pack installing through the C# updater.** The engine treats `installTo` and `folder` mode generically and I read that path, but nothing was run: there is no `dotnet` here, and the C# test edits (pack list, model assertions, the new selection test) were not compiled.
- **Quality of the starter head on the real encoder** (the tests use a toy encoder; the head learns from 180 spans-labelled blocks written by Claude).
- Whether `classify/` and its lazily imported `training` modules end up in the frozen exe; adding it to the inputs only makes CI rebuild when it changes. `QuickNotes.exe --diagnose` after the next build is the check.
- Anything on Windows.

### Next

Owner: after the next CI build, open the updater, tick Highlight training, and run `QuickNotes.exe --diagnose out.json` (look at `ml_pack`); then open Settings > Editor > Train highlights and check it reports the bundled model. Pin the two hashes.
