import { createRoot } from 'react-dom/client';
import type { ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types';
import '@excalidraw/excalidraw/index.css';
import {
  bytesToBase64,
  type ComponentAdapter,
  type ExportResult,
  type NativeExport,
} from '../adapter';

/**
 * The diagram component: flowcharts, mind maps, sketches. The editor is Excalidraw, a whiteboard
 * with shapes, arrows that stay attached to the shapes they join, text, undo and a style panel.
 *
 * Native document: Excalidraw's own JSON (`type: "excalidraw"`), with embedded pictures. The app
 * never reads it. The note shows an SVG that this file draws with Excalidraw's exporter.
 */
const EDITOR_VERSION = `excalidraw@${__EXCALIDRAW_VERSION__}`;
const NATIVE_FORMAT = 'excalidraw';
const MOUNT_TIMEOUT_MS = 60_000;
const EXPORT_PADDING = 16;

/** Excalidraw's built-in "Helvetica" family (id 2). Qt and Typst do not load fonts that come inside an
 * SVG, so a diagram must name a font the computer has; Helvetica resolves to Arial on Windows. */
const FONT_HELVETICA = 2;

/** What a new shape looks like. Clean lines instead of the sketchy default, black so the note can
 * recolour it for a dark theme (see `tint_svg` in ui/inline_images.py). */
const ITEM_DEFAULTS = {
  currentItemRoughness: 0,
  currentItemFontFamily: FONT_HELVETICA,
  currentItemStrokeColor: '#000000',
} as const;

/** Excalidraw's default ink. Exported pictures use pure black instead (see `tidySvg`). */
const EXCALIDRAW_INK = /#1e1e1e/gi;

/** Fields that change with every edit but say nothing about what the drawing looks like. */
const VOLATILE_FIELDS = new Set(['version', 'versionNonce', 'updated']);

type Scene = {
  elements: readonly Record<string, unknown>[];
  files: Record<string, { id: string }>;
  background: string;
};

/** A stable description of what is drawn, ignoring bookkeeping. Equal strings = the same drawing. */
export function fingerprint(scene: Scene): string {
  const elements = scene.elements.map((e) =>
    JSON.stringify(e, (k, v) => (VOLATILE_FIELDS.has(k) ? undefined : v)),
  );
  return JSON.stringify([elements, Object.keys(scene.files).sort(), scene.background]);
}

/** Make Excalidraw's SVG readable by Qt and Typst: black ink, and font families they can resolve.
 * Helvetica (the default here) is metric-compatible with the Liberation Sans the editor draws it in,
 * so it keeps its layout; a handwriting family chosen in the style panel cannot be reproduced outside
 * the editor and becomes the same sans-serif, with slightly different text widths. Code stays monospace. */
export function tidySvg(svg: string): string {
  return svg
    .replace(EXCALIDRAW_INK, '#000000')
    .replace(/font-family="([^"]*)"/g, (_whole, list: string) =>
      /cascadia/i.test(list)
        ? `font-family="Consolas, 'Courier New', monospace"`
        : 'font-family="Arial, Helvetica, sans-serif"',
    );
}

/** The words in the drawing, top to bottom then left to right, one text per line. */
export function outlineText(elements: readonly { type: string; text?: string; x: number; y: number }[]): string {
  return elements
    .filter((e) => e.type === 'text' && typeof e.text === 'string' && e.text.trim() !== '')
    .sort((a, b) => a.y - b.y || a.x - b.x)
    .map((e) => (e.text as string).trim().replace(/\s*\n\s*/g, ' '))
    .join('\n');
}

class DiagramAdapter implements ComponentAdapter {
  readonly id = 'diagram';
  readonly editorVersion = EDITOR_VERSION;
  // Escape belongs to the editor (leave a tool, finish typing in a shape); closing is the X or Cancel.
  readonly escapeCloses = false;

  private api: ExcalidrawImperativeAPI | null = null;
  private lib: typeof import('@excalidraw/excalidraw') | null = null;
  private baseline = '';
  private lastSeen = '';
  private ready = false;
  private changeHandlers: Array<() => void> = [];

  async mount(container: HTMLElement): Promise<void> {
    // Fonts are files next to the page (copied by vite.config.ts), never fetched from a CDN.
    (window as unknown as { EXCALIDRAW_ASSET_PATH: string }).EXCALIDRAW_ASSET_PATH = new URL(
      './',
      location.href,
    ).href;
    const lib = await import('@excalidraw/excalidraw');
    this.lib = lib;
    const { Excalidraw, MainMenu } = lib;

    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error('Excalidraw did not start within the time limit')),
        MOUNT_TIMEOUT_MS,
      );
      createRoot(container).render(
        <Excalidraw
          initialData={{ appState: { ...ITEM_DEFAULTS } }}
          excalidrawAPI={(api: ExcalidrawImperativeAPI) => {
            this.api = api;
            if (new URLSearchParams(location.search).has('debug')) {
              const w = window as unknown as { excalidrawAPI: ExcalidrawImperativeAPI; excalidrawLib: unknown };
              w.excalidrawAPI = api;
              w.excalidrawLib = lib; // the browser tests draw with convertToExcalidrawElements
            }
            clearTimeout(timer);
            resolve();
          }}
          onChange={() => this.onSceneChange()}
          UIOptions={{
            canvasActions: {
              // The shell owns Done / Cancel; files, sharing and theme do not apply to a note.
              loadScene: false,
              saveToActiveFile: false,
              export: false,
              saveAsImage: false,
              toggleTheme: false,
            },
          }}
          validateEmbeddable={false}
          aiEnabled={false}
          autoFocus
          handleKeyboardGlobally
          langCode="en"
          // A link in a diagram must never navigate the editor window away.
          onLinkOpen={(_element, event) => event.preventDefault()}
        >
          <MainMenu>
            <MainMenu.DefaultItems.ClearCanvas />
            <MainMenu.DefaultItems.ChangeCanvasBackground />
          </MainMenu>
        </Excalidraw>,
      );
    });
    await nextFrames(2);
  }

  private get a(): ExcalidrawImperativeAPI {
    if (!this.api) throw new Error('editor is not ready');
    return this.api;
  }

  private get l(): typeof import('@excalidraw/excalidraw') {
    if (!this.lib) throw new Error('editor is not ready');
    return this.lib;
  }

  private scene(): Scene {
    const a = this.a;
    return {
      elements: a.getSceneElements() as unknown as Record<string, unknown>[],
      files: a.getFiles() as unknown as Record<string, { id: string }>,
      background: a.getAppState().viewBackgroundColor,
    };
  }

  private onSceneChange() {
    if (!this.ready || !this.api) return;
    const now = this.sceneKey();
    if (now === this.lastSeen) return; // a scroll, zoom or tool change is not an edit
    this.lastSeen = now;
    this.changeHandlers.forEach((h) => h());
  }

  /** Cheap enough to run on every pointer move. */
  private sceneKey(): string {
    const a = this.a;
    return `${this.l.getSceneVersion(a.getSceneElementsIncludingDeleted())}|${a.getAppState().viewBackgroundColor}|${Object.keys(a.getFiles()).length}`;
  }

  async load(native: Uint8Array | null): Promise<void> {
    const { restore, CaptureUpdateAction } = this.l;
    const a = this.a;
    this.ready = false;
    let elements: readonly unknown[] = [];
    let appState: Record<string, unknown> = {};
    let files: Record<string, unknown> = {};
    if (native) {
      const doc = JSON.parse(new TextDecoder('utf-8').decode(native)); // fail here, clearly
      if (doc?.type !== 'excalidraw' || !Array.isArray(doc.elements)) {
        throw new Error('this is not an Excalidraw document');
      }
      const restored = restore(doc, null, null, { repairBindings: true });
      elements = restored.elements;
      appState = { viewBackgroundColor: restored.appState.viewBackgroundColor };
      files = restored.files as Record<string, unknown>;
    }
    if (Object.keys(files).length) a.addFiles(Object.values(files) as never);
    a.updateScene({
      elements: elements as never,
      appState: { ...ITEM_DEFAULTS, ...appState } as never,
      captureUpdate: CaptureUpdateAction.NEVER, // undo must not be able to blank the document just opened
    });
    a.history.clear();
    if (elements.length) a.scrollToContent(a.getSceneElements(), { fitToViewport: true, viewportZoomFactor: 0.9 });
    await nextFrames(2); // let the editor settle (it may normalise a little) before taking the baseline
    this.baseline = fingerprint(this.scene());
    this.lastSeen = this.sceneKey();
    this.ready = true;
  }

  /** Excalidraw's JSON without the view (scroll, zoom, selection), so equal drawings give equal bytes. */
  private nativeText(): string {
    const a = this.a;
    const doc = JSON.parse(
      this.l.serializeAsJSON(a.getSceneElements(), a.getAppState(), a.getFiles(), 'local'),
    );
    doc.source = EDITOR_VERSION;
    doc.appState = { viewBackgroundColor: a.getAppState().viewBackgroundColor };
    return JSON.stringify(doc);
  }

  async exportNative(): Promise<NativeExport> {
    return {
      native: bytesToBase64(new TextEncoder().encode(this.nativeText())),
      native_format: NATIVE_FORMAT,
      empty: this.a.getSceneElements().length === 0,
    };
  }

  async exportAll(): Promise<ExportResult> {
    const a = this.a;
    const elements = a.getSceneElements();
    const native = bytesToBase64(new TextEncoder().encode(this.nativeText()));
    const base = { native, native_format: NATIVE_FORMAT, editor_version: EDITOR_VERSION };
    if (elements.length === 0) {
      return { ...base, empty: true, svg: '', text: '', text_format: '', warnings: [] };
    }
    const warnings: string[] = [];

    let svg = '';
    try {
      const node = await this.l.exportToSvg({
        elements,
        appState: { exportBackground: false, viewBackgroundColor: a.getAppState().viewBackgroundColor },
        files: a.getFiles(),
        exportPadding: EXPORT_PADDING,
        skipInliningFonts: true, // Qt and Typst ignore embedded fonts; this keeps the picture small
      });
      svg = tidySvg(new XMLSerializer().serializeToString(node));
    } catch (e) {
      warnings.push(`svg: ${describe(e)}`);
    }

    const text = outlineText(elements as never);
    return { ...base, empty: false, svg, text, text_format: text ? 'text' : '', warnings };
  }

  async isDirty(): Promise<boolean> {
    return fingerprint(this.scene()) !== this.baseline;
  }

  onChange(handler: () => void): void {
    this.changeHandlers.push(handler);
  }
}

function nextFrames(n: number): Promise<void> {
  return new Promise((resolve) => {
    const step = (left: number) => (left <= 0 ? resolve() : requestAnimationFrame(() => step(left - 1)));
    step(n);
  });
}

function describe(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export async function createDiagramAdapter(): Promise<ComponentAdapter> {
  return new DiagramAdapter();
}
