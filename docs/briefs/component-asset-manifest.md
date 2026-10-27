# Component specs
 
Every editor-backed component type (chemistry, mind map, flowchart, ...) has one spec file here, `<type>.md`, written by the subsystem that owns it. The storage layer (see `plans/storage-asset-redesign.md`, section 4.1) stores a component as an immutable **manifest** and enforces only a common envelope; this spec is where the type's own behaviour is defined.
 
## Envelope enforced by storage (do not change per type)
 
```
{ "type": "<string>", "schema_version": <int>,
  "text":  { "<name>": "<string>", ... },     // small strings, stored inline in SQLite
  "blobs": { "<name>": "<sha256 hex>", ... } }  // larger bytes, in the asset store
```
 
Limits (fixed in `storage/manifest.py`, enforced when a manifest is created): 64 KiB per text field, 256 KiB per manifest, at most 32 text fields and 16 blobs; type matches `[a-z][a-z0-9_-]{0,63}`, field and blob names `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}`. Previews are not part of the manifest.
 
## Template for `<type>.md`
 
1. **Purpose and owner**: what the component is, which module owns it.
2. **Text fields**: each name, meaning, size limit. Mark which feed the note's searchable text, and which is the clipboard text.
3. **Blobs**: each name, format, typical size, whether it is the editor's native document.
4. **Editing**: how a checkpoint draft is produced, how often, and what "Done" commits.
5. **Preview**: how it is generated (headless or via the web subsystem), the renderer version string used as the cache key, and the placeholder shown when it is missing.
6. **Export**: how the component produces its export file on demand, and the file format.
7. **Schema versions**: current version, how older versions are read, and the rule for unknown newer versions (keep intact, show "unsupported").
8. **Failure behaviour**: what the note shows if the blob is missing, corrupt, or the subsystem is unavailable.
9. **Tests**: round trip through the note HTML, restore from a snapshot, regeneration of a missing preview.
 