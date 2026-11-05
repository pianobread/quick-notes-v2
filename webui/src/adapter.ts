/**
 * What the shell needs from an editor. One adapter per component type; the host
 * never sees anything editor specific. To add a component (mind map, flowchart,
 * ...) write one of these and register it in `adapters/index.ts`.
 */
export interface ExportResult {
  /** True when the canvas holds nothing; svg and text are then empty. */
  empty: boolean;
  /** The editor's own document, base64 of its bytes. Opaque to everyone but the adapter. */
  native: string;
  /** What `native` is (e.g. "ket"), so a later reader knows how to treat it. */
  native_format: string;
  /** A standalone SVG picture for the note ("" when empty). */
  svg: string;
  /** Text for clipboard use ("" when empty). */
  text: string;
  /** What `text` is (e.g. "smiles", "molfile"); "" when there is none. */
  text_format: string;
  /** Non-fatal problems met while exporting (e.g. a format that could not be produced). */
  warnings: string[];
  /** Editor name and version, usable as a preview-cache key. */
  editor_version: string;
}

export interface NativeExport {
  native: string;
  native_format: string;
  empty: boolean;
}

export interface ComponentAdapter {
  readonly id: string;
  readonly editorVersion: string;
  /** Does Escape close the window (ask about unsaved changes)? Default yes. An editor that uses
   * Escape itself (leave a tool, stop typing) sets this to false; Cancel and the X still close. */
  readonly escapeCloses?: boolean;
  /** Build the editor inside `container`; resolves when it can accept `load`. */
  mount(container: HTMLElement): Promise<void>;
  /** Show this document (null = a blank canvas). Resets the "changed" baseline. */
  load(native: Uint8Array | null): Promise<void>;
  /** Native document only; cheap enough for periodic draft checkpoints. */
  exportNative(): Promise<NativeExport>;
  /** Native document, picture and text. */
  exportAll(): Promise<ExportResult>;
  /** Has the document changed since `load`? */
  isDirty(): Promise<boolean>;
  /** Called after any edit (not debounced). */
  onChange(handler: () => void): void;
}

export function bytesToBase64(bytes: Uint8Array): string {
  let s = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    s += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(s);
}

export function base64ToBytes(b64: string): Uint8Array {
  const s = atob(b64);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}
