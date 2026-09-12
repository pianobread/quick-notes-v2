# Quick Notes — Windows Python Notes Utility

Build a lightweight Windows desktop notes application in Python called **Quick Notes**.

The goal is to create a small, fast utility for taking notes quickly, not a full productivity platform.

## 1. Core philosophy

The application should prioritize:

1. Extremely fast note taking
2. A borderless, semi-transparent window
3. Global keyboard shortcuts
4. A simple rich-text editor
5. Reliable autosaving/persistence
6. Minimal customization
7. Simple note management
8. Clean, modular, maintainable code

Do **not** add unnecessary features such as accounts, cloud synchronization, collaboration, AI, dashboards, calendars, task-management systems, elaborate workspaces, or other productivity-suite functionality.

The application should feel like a small Windows utility that can be summoned whenever the user wants to write something down.

---

# 2. Window and interaction

The main notes window must be:

- Borderless
- Semi-transparent
- Resizable
- Lightweight
- Keyboard-friendly
- Capable of appearing above other applications
- Capable of receiving focus immediately when summoned

There should be no traditional Windows title bar.

The window should have a clean, minimal appearance and should not waste space on unnecessary UI.

The transparency/appearance should make it practical to keep the window over another application while taking notes.

The application should launch into the background/tray if appropriate rather than requiring the main window to remain permanently visible.

---

# 3. Global keyboard shortcuts

There must be **two configurable global keyboard shortcuts**.

### Shortcut 1 — New Note

Pressing this shortcut must:

1. Show the Quick Notes window if hidden.
2. Create a completely new note.
3. Focus the editor immediately.
4. Place the cursor where the user can begin typing immediately.

The user should not have to click a button to start writing.

This shortcut must always mean **new note**, even if another note is currently open.

### Shortcut 2 — Previous Note

Pressing this shortcut must:

1. Show the Quick Notes window if hidden.
2. Open the previous note.
3. Focus the editor.

If the Quick Notes window is already visible and the current note is already the previous note, pressing the shortcut again should **hide the window**.

The intended interaction should therefore be approximately:

```text
Previous-note shortcut
        ↓
show previous note
        ↓
press again
        ↓
hide window
```

The exact navigation behavior should be implemented sensibly and documented in the code.

Both shortcuts must work globally while Quick Notes is running, even when another Windows application has focus.

The shortcuts must be configurable through settings.

---

# 4. Notes

Notes should be simple.

Each note should have at minimum:

- Unique ID
- Content
- Creation timestamp
- Modification timestamp

The note's displayed/name should automatically be derived from its **first line**.

For example:

```text
Remember to buy milk
2 liters
Bread
Eggs
```

The note should be named:

```text
Remember to buy milk
```

Do not require the user to separately enter a note title.

If the first line is empty, use a sensible fallback such as:

```text
Untitled
```

If the first line is very long, truncate it appropriately for display without modifying the actual note content.

Changing the first line should therefore automatically change the displayed note name.

---

# 5. Rich-text editor

The editor should support useful basic rich-text functionality without becoming a full document editor.

Support:

- Normal text
- Bold
- Italic
- Underline
- Strikethrough
- Headings
- Bulleted lists
- Numbered lists
- Checkboxes
- Hyperlinks
- Basic text alignment
- Basic code formatting

The editor should remain visually simple.

Avoid adding dozens of formatting controls merely because the underlying toolkit supports them.

The editor should feel closer to a lightweight modern text editor than Microsoft Word.

---

# 6. Equation support

Include basic support for **properly rendered mathematical equations**.

This feature is important because plain-text representations such as:

```text
(x^2 + y^2) / z
```

are unpleasant to read.

The user should be able to enter an equation using a reasonable mathematical notation and have it rendered visually as an actual mathematical equation.

For example, something equivalent to:

```text
\frac{x^2 + y^2}{z}
```

should be capable of being displayed as a properly typeset fraction.

Keep this feature intentionally limited.

Do not attempt to recreate a full mathematical typesetting application.

Prefer a mature existing rendering solution/library if one can be integrated without making the application unnecessarily heavy.

Equations should be treated as one type of content inside a note rather than as a separate application mode.

If there are technical limitations to equation rendering in the chosen GUI/editor framework, implement the simplest robust solution rather than creating an enormous custom rendering engine.

---

# 7. Appearance customization

Customization should be intentionally minimal.

Provide settings for:

- Window opacity
- Window width
- Window height
- Text size
- Editor font
- Background color
- Text color
- Accent color

Optionally support:

- Corner radius, if easy to implement cleanly
- Light/dark/system appearance

Do not build an elaborate theme engine.

The purpose of customization is simply to let the user make the utility comfortable to look at.

---

# 8. Persistence and autosaving

Notes must persist between application launches.

Use **SQLite** as the default storage mechanism unless there is a strong technical reason not to.

The application should automatically save changes.

Autosaving should be reliable enough that closing the application or experiencing a normal crash should not result in significant loss of notes.

Use appropriate transactions and safe database operations.

The application should gracefully handle cases such as:

- Database not existing yet
- Database being temporarily unavailable
- Missing attachment/resource files
- Unexpected application shutdown

Do not silently discard user data.

---

# 9. Search and note management

Provide a simple way to browse existing notes.

At minimum, the user should be able to:

- See existing notes
- Select a note
- Search notes
- Create a new note
- Delete a note

Search should search at least:

- Note content
- Automatically generated note name

Keep note management simple.

Do not introduce complex folder/workspace/database functionality unless it is genuinely necessary.

---

# 10. Storage architecture

The UI must **not** directly interact with SQLite.

Use a separate persistence layer.

For example:

```text
UI
 ↓
Application / Note Manager
 ↓
Repository
 ↓
SQLite
```

The UI should request operations from application logic rather than containing SQL/database code.

This is important for maintainability and future changes.

---

# 11. Modular architecture

The project must be divided into logical modules.

Do NOT put the entire application into one large Python file.

At the same time, do NOT over-engineer the project.

The goal is simply to make the code understandable and debuggable.

A reasonable initial structure would be:

```text
quick_notes/
│
├── main.py
│
├── app/
│   ├── application.py
│   ├── note_manager.py
│   └── settings.py
│
├── models/
│   └── note.py
│
├── storage/
│   ├── database.py
│   └── notes_repository.py
│
├── ui/
│   ├── main_window.py
│   ├── editor.py
│   └── settings_window.py
│
├── shortcuts/
│   └── global_shortcut.py
│
└── resources/
    └── ...
```

This structure is only a guideline. Modify it when there is a clear reason.

### Architectural rules

UI code, persistence, application logic, configuration, keyboard shortcuts, and utility functionality should be separated.

Each module should have a clear responsibility.

Avoid giant classes that manage unrelated parts of the application.

The application logic should not directly manipulate UI widgets.

The UI should communicate with application logic through clear interfaces.

The storage implementation should be replaceable without rewriting the UI.

Do not create abstractions purely for the sake of having abstractions.

For a small application, avoid unnecessary:

- Dependency injection frameworks
- Service locators
- Abstract factory hierarchies
- Excessive interfaces
- Dozens of tiny modules
- Elaborate event systems
- Complex plugin frameworks

**Modularity means understandable separation of responsibilities, not architectural complexity.**

---

# 12. Recommended Python technologies

Use a sensible lightweight Python desktop stack.

Prefer:

- **PySide6** for the GUI
- **SQLite** for persistence
- A suitable lightweight/mature rich-text mechanism
- A suitable mathematical equation rendering solution
- **Pillow** only if image handling actually requires it
- **pytest** for tests where useful
- **PyInstaller** or an equivalent sensible solution for packaging a Windows executable

Do not add dependencies simply because they make a small amount of straightforward code slightly shorter.

Every dependency should have a clear purpose.

---

# 13. Windows integration

The application is specifically intended for Windows.

Support appropriate Windows behavior including:

- Global keyboard shortcuts
- System tray/background operation where appropriate
- Proper application icon
- Normal Windows application packaging
- Appropriate use of Windows user-data/configuration directories
- Drag and drop where useful
- Normal clipboard behavior
- Proper focus handling

The application should not require administrator privileges for normal operation.

---

# 14. Performance

The application should be lightweight.

It should:

- Start quickly
- Consume reasonable amounts of RAM
- Avoid unnecessary background processes
- Avoid constant polling where event-driven mechanisms are available
- Avoid unnecessary animations
- Avoid unnecessary rendering work
- Remain responsive while typing

The main use case is opening the utility for a few seconds to write something down.

Do not sacrifice this simplicity for feature completeness.

---

# 15. Error handling

User data is important.

Handle errors gracefully.

The application should not crash because:

- A note contains unusual text
- A database operation fails
- A shortcut registration fails
- A malformed equation is entered
- A rendering operation fails
- A configuration value is invalid

Where appropriate, show a concise user-facing error and log technical details separately.

Do not expose Python tracebacks to normal users.

---

# 16. Testing

Include basic automated tests for important non-UI functionality.

At minimum test:

- Creating notes
- Loading notes
- Updating notes
- Deleting notes
- Automatic note-name generation from the first line
- Empty-note naming
- Persistence
- Searching
- Settings loading/saving

UI-specific behavior should be tested where practical, but do not create a huge testing framework for a small application.

---

# 17. Development approach

Build the application incrementally.

Do not attempt to implement every feature in one enormous file or one enormous class.

Recommended order:

### Phase 1 — Foundation

Implement:

- Project structure
- Application startup
- SQLite persistence
- Note model
- Repository
- Basic window
- Basic editor
- Creating/loading/saving notes

### Phase 2 — Core utility behavior

Implement:

- Borderless window
- Transparency
- Global shortcuts
- New-note shortcut
- Previous-note shortcut
- Hide/show behavior
- Automatic note naming

### Phase 3 — Editor

Implement:

- Rich-text formatting
- Checkboxes
- Links
- Code formatting
- Basic equation support

### Phase 4 — Utility features

Implement:

- Note browsing
- Search
- Delete
- Autosave
- Settings

### Phase 5 — Polish

Implement:

- Windows integration
- Error handling
- Packaging
- Performance improvements
- Basic tests
- UI polish

At every phase, keep the application runnable.

Do not leave the project in a state where everything depends on unfinished future components.

---

# 18. Important scope constraint

When deciding whether to add something, ask:

> **Does this make quickly taking and retrieving notes better?**

If the answer is no, do not add it unless it is necessary for the architecture.

The application should remain a **small utility**.

The most important feature is:

```text
Keyboard shortcut
       ↓
Instantly available
       ↓
Type
       ↓
Done
```

Everything else exists to support that experience.

---

# 19. Code quality requirement

Write code that another developer can realistically debug.

Prefer straightforward Python over clever Python.

Use meaningful names.

Keep functions reasonably small.

Document non-obvious behavior.

Do not hide important behavior behind excessive abstractions.

Do not duplicate large sections of code when a small shared function is appropriate.

Do not put unrelated functionality into one file simply because the application is small.

The final project should feel like a collection of simple components that work together, rather than one enormous script.

---

# 20. Final requirement

Before considering the implementation complete, verify all of the following:

- The application starts normally on Windows.
- The main window is borderless.
- The window is semi-transparent.
- The global new-note shortcut works while another application has focus.
- The new-note shortcut immediately creates and focuses a new note.
- The previous-note shortcut opens the previous note.
- Pressing the previous-note shortcut again hides the window according to the specified behavior.
- Notes persist after restarting the application.
- Note names are automatically derived from the first line.
- Rich text works.
- Mathematical equations can be rendered properly.
- Basic appearance settings work.
- The application remains lightweight and responsive.
- The code is separated into logical modules.
- No major component has been unnecessarily coupled to the UI.
- There is no giant monolithic Python file containing the entire application.
- No unnecessary productivity-suite features have been added.