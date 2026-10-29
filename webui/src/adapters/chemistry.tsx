import { createRoot } from 'react-dom/client';
import { Editor } from 'ketcher-react';
import { StandaloneStructServiceProvider } from 'ketcher-standalone';
import type { Ketcher } from 'ketcher-core';
import 'ketcher-react/dist/index.css';
import {
  bytesToBase64,
  type ComponentAdapter,
  type ExportResult,
  type NativeExport,
} from '../adapter';

const EDITOR_VERSION = `ketcher@${__KETCHER_VERSION__}`;
const NATIVE_FORMAT = 'ket';
const BLANK_KET = '{"root":{"nodes":[]}}';
const MOUNT_TIMEOUT_MS = 90_000;

/** An empty canvas is a KET document whose root has no nodes. */
export function isEmptyKet(ket: string): boolean {
  try {
    const nodes = JSON.parse(ket)?.root?.nodes;
    return !Array.isArray(nodes) || nodes.length === 0;
  } catch {
    return false; // unreadable: treat as content so it is never silently dropped
  }
}

class ChemistryAdapter implements ComponentAdapter {
  readonly id = 'chemistry';
  readonly editorVersion = EDITOR_VERSION;
  private ketcher: Ketcher | null = null;
  private baseline = BLANK_KET;
  private changeHandlers: Array<() => void> = [];

  mount(container: HTMLElement): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error('Ketcher did not start within the time limit')),
        MOUNT_TIMEOUT_MS,
      );
      const provider = new StandaloneStructServiceProvider();
      createRoot(container).render(
        <Editor
          staticResourcesUrl="./"
          structServiceProvider={provider}
          disableMacromoleculesEditor
          errorHandler={(message: string) => console.error('[ketcher]', message)}
          buttons={{
            // These need a server, a GPU viewer or help pages we do not ship.
            recognize: { hidden: true },
            miew: { hidden: true },
            help: { hidden: true },
            about: { hidden: true },
            fullscreen: { hidden: true },
          }}
          onInit={(k: Ketcher) => {
            this.ketcher = k;
            // Handy in dev tools and used by the browser tests (?debug=1).
            if (new URLSearchParams(location.search).has('debug')) {
              (window as unknown as { ketcher: Ketcher }).ketcher = k;
            }
            k.changeEvent.add(() => this.changeHandlers.forEach((h) => h()));
            clearTimeout(timer);
            resolve();
          }}
        />,
      );
    });
  }

  private get k(): Ketcher {
    if (!this.ketcher) throw new Error('editor is not ready');
    return this.ketcher;
  }

  async load(native: Uint8Array | null): Promise<void> {
    const text = native ? new TextDecoder('utf-8').decode(native) : BLANK_KET;
    if (native) JSON.parse(text); // fail here, clearly, rather than inside Ketcher
    await this.k.setMolecule(text);
    this.baseline = await this.k.getKet();
  }

  async exportNative(): Promise<NativeExport> {
    const ket = await this.k.getKet();
    return {
      native: bytesToBase64(new TextEncoder().encode(ket)),
      native_format: NATIVE_FORMAT,
      empty: isEmptyKet(ket),
    };
  }

  async exportAll(): Promise<ExportResult> {
    const ket = await this.k.getKet();
    const native = bytesToBase64(new TextEncoder().encode(ket));
    const base = { native, native_format: NATIVE_FORMAT, editor_version: EDITOR_VERSION };
    if (isEmptyKet(ket)) {
      return { ...base, empty: true, svg: '', text: '', text_format: '', warnings: [] };
    }
    const warnings: string[] = [];

    let svg = '';
    try {
      const blob = await this.k.generateImage(ket, { outputFormat: 'svg' });
      svg = await blob.text();
    } catch (e) {
      warnings.push(`svg: ${describe(e)}`);
    }

    let text = '';
    let textFormat = '';
    try {
      text = await this.k.getSmiles();
      textFormat = 'smiles';
    } catch (e) {
      warnings.push(`smiles: ${describe(e)}`);
      try {
        text = await this.k.getMolfile('v3000');
        textFormat = 'molfile';
      } catch (e2) {
        warnings.push(`molfile: ${describe(e2)}`);
      }
    }
    return { ...base, empty: false, svg, text, text_format: textFormat, warnings };
  }

  async isDirty(): Promise<boolean> {
    return (await this.k.getKet()) !== this.baseline;
  }

  onChange(handler: () => void): void {
    this.changeHandlers.push(handler);
  }
}

function describe(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

export async function createChemistryAdapter(): Promise<ComponentAdapter> {
  return new ChemistryAdapter();
}
