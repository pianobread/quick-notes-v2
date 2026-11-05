import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { cpSync, existsSync, readFileSync, rmSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const ketcherVersion = JSON.parse(
  readFileSync(new URL('./node_modules/ketcher-react/package.json', import.meta.url), 'utf8'),
).version as string;

const excalidrawVersion = JSON.parse(
  readFileSync(new URL('./node_modules/@excalidraw/excalidraw/package.json', import.meta.url), 'utf8'),
).version as string;

// The bundle is loaded by the web host from a local folder (WebView2 virtual
// host mapping), never from the network, so every URL must be relative.
// ketcher-core's ESM build still calls CommonJS `require('raphael')`, which does
// not exist in a browser. Turn that one call into a real import.
const raphaelRequireFix = {
  name: 'raphael-require-fix',
  enforce: 'pre' as const,
  transform(code: string, id: string) {
    if (!id.includes('raphael-ext.modern.js')) return null;
    if (!code.includes("require('raphael')")) return null;
    return {
      code: "import __raphael from 'raphael';\n" + code.replace("require('raphael')", '__raphael'),
      map: null,
    };
  },
};

// Excalidraw loads its fonts from files at run time (by default from a CDN). Copy them next to the
// page so the diagram editor works offline (adapters/diagram.tsx points EXCALIDRAW_ASSET_PATH at
// the page folder). Xiaolai (13 MB of CJK glyphs) is left out: text in those scripts falls back to a
// system font.
const excalidrawFonts = {
  name: 'excalidraw-fonts',
  apply: 'build' as const,
  closeBundle() {
    const from = fileURLToPath(new URL('./node_modules/@excalidraw/excalidraw/dist/prod/fonts', import.meta.url));
    const to = fileURLToPath(new URL('./dist/fonts', import.meta.url));
    if (!existsSync(from)) throw new Error('excalidraw fonts folder not found: ' + from);
    cpSync(from, to, { recursive: true });
    rmSync(`${to}/Xiaolai`, { recursive: true, force: true });
  },
};

export default defineConfig({
  base: './',
  plugins: [raphaelRequireFix, react(), excalidrawFonts],
  resolve: {
    // ketcher-core imports Node's `events`; use the npm polyfill, not Vite's empty stub.
    alias: { events: fileURLToPath(new URL('./node_modules/events/events.js', import.meta.url)) },
  },
  define: {
    'process.env': {},
    global: 'globalThis',
    __KETCHER_VERSION__: JSON.stringify(ketcherVersion),
    __EXCALIDRAW_VERSION__: JSON.stringify(excalidrawVersion),
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 8000,
    target: 'es2020',
  },
  worker: { format: 'es' },
});
