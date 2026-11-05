// Browser test for the shell + chemistry adapter, against the real Ketcher bundle.
// A stand-in for WebView2's `window.chrome.webview` captures what the page posts
// and lets the test play the host. Run: npm run build && npm test
import { createRequire } from 'node:module';
import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const dist = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'dist');
const types = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.wasm': 'application/wasm', '.json': 'application/json', '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.png': 'image/png' };

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://x');
  const file = path.join(dist, url.pathname === '/' ? 'index.html' : url.pathname);
  if (!file.startsWith(dist)) { res.writeHead(403).end(); return; }
  try {
    const body = await readFile(file);
    res.writeHead(200, { 'content-type': types[path.extname(file)] ?? 'application/octet-stream' }).end(body);
  } catch { res.writeHead(404).end(); }
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const base = `http://127.0.0.1:${server.address().port}/`;

const browser = await chromium.launch();
let failures = 0;
async function test(name, fn) {
  const context = await browser.newContext();
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  await page.addInitScript(() => {
    window.__posted = [];
    const listeners = [];
    window.chrome = { webview: {
      postMessage: (m) => window.__posted.push(JSON.parse(JSON.stringify(m))),
      addEventListener: (_n, h) => listeners.push(h),
    } };
    window.__host = (m) => listeners.forEach((h) => h({ data: m }));
  });
  const t = Date.now();
  try {
    await fn(page);
    console.log(`ok   ${name} (${Date.now() - t} ms)`);
  } catch (e) {
    failures++;
    console.log(`FAIL ${name}\n     ${e.stack ?? e}`);
  } finally {
    if (errors.length) console.log('     page errors:', errors);
    await context.close();
  }
}

const open = async (page) => { await page.goto(base + '?component=chemistry&debug=1'); await waitFor(page, 'ready'); };
const waitFor = async (page, type, from = 0, timeout = 20000) => {
  const h = await page.waitForFunction(([t, f]) => window.__posted.slice(f).find((m) => m.type === t), [type, from], { timeout });
  return h.jsonValue();
};
const count = (page) => page.evaluate(() => window.__posted.length);
const host = (page, m) => page.evaluate((x) => window.__host(x), m);
const draw = (page, smiles) => page.evaluate((s) => window.ketcher.setMolecule(s), smiles);
const b64json = (b64) => JSON.parse(Buffer.from(b64, 'base64').toString('utf8'));

await test('announces itself with protocol and editor version', async (page) => {
  await open(page);
  const ready = await waitFor(page, 'ready');
  assert.equal(ready.protocol, 1);
  assert.equal(ready.component, 'chemistry');
  assert.match(ready.editor_version, /^ketcher@\d/);
});

await test('blank load, draw, Done -> native + svg + text', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null, title: 'New diagram' });
  const loaded = await waitFor(page, 'loaded');
  assert.equal(loaded.blank, true);
  await draw(page, 'OC(=O)Cc1ccccc1');
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.equal(m.changed, true);
  const r = m.result;
  assert.equal(r.empty, false);
  assert.equal(r.native_format, 'ket');
  assert.ok(b64json(r.native).root.nodes.length > 0, 'native is KET with content');
  assert.match(r.svg, /^<\?xml|^<svg/);
  assert.match(r.svg, /<\/svg>\s*$/);
  assert.equal(r.text_format, 'smiles');
  assert.ok(r.text.length > 3, `smiles was ${r.text}`);
  assert.deepEqual(r.warnings, []);
  console.log('     smiles =', r.text, '| svg bytes =', r.svg.length);
});

await test('reopen with the same native blob; untouched Done reports changed=false', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await draw(page, 'CC(=O)Oc1ccccc1C(=O)O'); // aspirin
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  // New page = new editor session, as the app would do.
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native, title: 'Edit' });
  await waitFor(page, 'loaded');
  await page.click('#done');
  const again = await waitFor(page, 'submit');
  assert.equal(again.changed, false);
  // Ketcher re-centres on load, so bytes can differ by ~1e-7 in coordinates. That is
  // why the host reports `changed`: callers keep the old blob when it is false.
  assert.deepEqual(b64json(again.result.native).root, b64json(first.native).root);
  assert.equal(again.result.text, first.text);
});

await test('editing after reopen reports changed=true', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await draw(page, 'CCO');
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native });
  await waitFor(page, 'loaded');
  await draw(page, 'CCCCO');
  const from = await count(page);
  await page.click('#done');
  const m = await waitFor(page, 'submit', from - 1);
  assert.equal(m.changed, true);
  assert.notEqual(m.result.native, first.native);
});

await test('empty canvas -> empty=true, no svg/text', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.equal(m.result.empty, true);
  assert.equal(m.result.svg, '');
  assert.equal(m.result.text, '');
});

await test('reaction exports a reaction SMILES', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await draw(page, 'CC(=O)O.OCC>>CC(=O)OCC.O');
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.match(m.result.text, />>/);
  assert.match(m.result.svg, /<svg/);
});

await test('draft checkpoint is posted after an edit', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await draw(page, 'c1ccccc1');
  const d = await waitFor(page, 'draft');
  assert.equal(d.native_format, 'ket');
  assert.equal(d.empty, false);
});

await test('snapshot command returns a full result without closing', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  await draw(page, 'CCN');
  await host(page, { type: 'snapshot', request_id: 'r1' });
  const m = await waitFor(page, 'snapshot_result');
  assert.equal(m.request_id, 'r1');
  assert.equal(m.result.empty, false);
});

await test('request_close: clean -> cancel; dirty -> modal, keep / discard / save', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: null });
  await waitFor(page, 'loaded');
  let from = await count(page);
  await host(page, { type: 'request_close' });
  await waitFor(page, 'cancel', from);

  await draw(page, 'CCO');
  from = await count(page);
  await host(page, { type: 'request_close' });
  await page.waitForSelector('#modal.show');
  await page.click('#m-keep');
  await waitFor(page, 'close_aborted', from);

  from = await count(page);
  await host(page, { type: 'request_close' });
  await page.waitForSelector('#modal.show');
  await page.click('#m-save');
  const sub = await waitFor(page, 'submit', from);
  assert.equal(sub.changed, true);

  from = await count(page);
  await host(page, { type: 'request_close' });
  await page.waitForSelector('#modal.show');
  await page.click('#m-discard');
  await waitFor(page, 'cancel', from);
});

await test('garbage native is reported as an error, editor stays usable', async (page) => {
  await open(page);
  await host(page, { type: 'load', native: Buffer.from('not json at all').toString('base64') });
  const e = await waitFor(page, 'error');
  assert.match(e.message, /could not open/);
  assert.notEqual(e.fatal, true);
});

await test('unknown component is a fatal error', async (page) => {
  await page.goto(base + '?component=nope');
  const e = await waitFor(page, 'error', 0, 15000);
  assert.equal(e.fatal, true);
});


// ---- the diagram component (Excalidraw) -------------------------------------------------------------

const openD = async (page) => { await page.goto(base + '?component=diagram&debug=1'); await waitFor(page, 'ready'); };
const loadBlank = async (page) => { await host(page, { type: 'load', native: null, title: 'New diagram' }); await waitFor(page, 'loaded'); };
/** Two labelled shapes joined by an arrow that is bound to both. */
const drawFlow = (page, a = 'Start', b = 'Decide') => page.evaluate(([a, b]) => {
  const lib = window.excalidrawLib, api = window.excalidrawAPI;
  const els = lib.convertToExcalidrawElements([
    { type: 'rectangle', id: 'a', x: 0, y: 0, width: 160, height: 60, label: { text: a } },
    { type: 'diamond', id: 'b', x: 260, y: 0, width: 160, height: 80, label: { text: b } },
    { type: 'arrow', x: 160, y: 30, start: { id: 'a' }, end: { id: 'b' } },
  ]);
  api.updateScene({ elements: [...api.getSceneElements(), ...els] });
}, [a, b]);

await test('diagram: announces itself with protocol and editor version', async (page) => {
  await openD(page);
  const ready = await waitFor(page, 'ready');
  assert.equal(ready.protocol, 1);
  assert.equal(ready.component, 'diagram');
  assert.match(ready.editor_version, /^excalidraw@\d/);
});

await test('diagram: draw, Done -> native + svg + outline text; fonts come from the local folder', async (page) => {
  const outside = [];
  const missing = [];
  page.on('request', (r) => { const u = new URL(r.url()); if (!['127.0.0.1', 'localhost'].includes(u.hostname) && u.protocol.startsWith('http')) outside.push(r.url()); });
  page.on('response', (r) => { if (r.status() >= 400) missing.push(`${r.status()} ${r.url()}`); });
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.equal(m.changed, true);
  const r = m.result;
  assert.equal(r.empty, false);
  assert.equal(r.native_format, 'excalidraw');
  const doc = b64json(r.native);
  assert.equal(doc.type, 'excalidraw');
  assert.ok(doc.elements.length >= 4, 'two shapes, two labels, one arrow');
  assert.deepEqual(Object.keys(doc.appState), ['viewBackgroundColor'], 'the view is not part of the document');
  assert.match(r.svg, /^<svg/);
  assert.match(r.svg, /<\/svg>$/);
  assert.doesNotMatch(r.svg, /@font-face/, 'no embedded fonts: Qt and Typst ignore them');
  assert.doesNotMatch(r.svg, /#1e1e1e/i, "Excalidraw's ink is turned into pure black so the note can tint it");
  assert.match(r.svg, /stroke="#000000"/);
  assert.doesNotMatch(r.svg, /font-family="Helvetica/, 'a family list Qt can resolve');
  assert.equal(r.text_format, 'text');
  assert.equal(r.text, 'Start\nDecide');
  assert.deepEqual(r.warnings, []);
  assert.deepEqual(outside, [], 'nothing may be fetched from the network');
  assert.deepEqual(missing, [], 'every file the page asks for exists');
  const arrow = doc.elements.find((e) => e.type === 'arrow');
  assert.ok(arrow.startBinding && arrow.endBinding, 'the arrow stays attached to both shapes');
  console.log('     svg bytes =', r.svg.length, '| native bytes =', Buffer.from(r.native, 'base64').length);
});

await test('diagram: shapes drawn with the mouse are clean, black and use the plain font', async (page) => {
  await openD(page);
  await loadBlank(page);
  await page.mouse.click(550, 350); // focus the canvas
  await page.keyboard.press('2'); // rectangle tool
  await page.mouse.move(300, 250); await page.mouse.down(); await page.mouse.move(480, 330, { steps: 5 }); await page.mouse.up();
  await page.keyboard.press('Enter'); // type a label inside the shape
  await page.keyboard.type('Hello');
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  const els = b64json(m.result.native).elements;
  const box = els.find((e) => e.type === 'rectangle');
  const label = els.find((e) => e.type === 'text');
  assert.equal(box.roughness, 0, 'architect style, not sketchy');
  assert.equal(box.strokeColor, '#000000');
  assert.equal(label.fontFamily, 2, 'Helvetica');
  assert.equal(label.text, 'Hello');
  assert.equal(m.result.text, 'Hello');
  assert.match(m.result.svg, /font-family="Arial, Helvetica, sans-serif"/);
});

await test('diagram: every font family in the picture is one Qt can resolve', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page); // skeleton labels default to the handwriting font
  await page.evaluate(() => {
    const api = window.excalidrawAPI, lib = window.excalidrawLib;
    api.updateScene({ elements: [...api.getSceneElements(), ...lib.convertToExcalidrawElements([{ type: 'text', x: 0, y: 200, text: 'code', fontFamily: 3 }])] });
  });
  await page.click('#done');
  const svg = (await waitFor(page, 'submit')).result.svg;
  const families = new Set(svg.match(/font-family="[^"]*"/g));
  assert.deepEqual([...families].sort(), [`font-family="Arial, Helvetica, sans-serif"`, `font-family="Consolas, 'Courier New', monospace"`]);
  assert.doesNotMatch(svg, /Excalifont|Xiaolai|Virgil/);
});

await test('diagram: reopen with the same blob; untouched Done reports changed=false', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native, title: 'Edit' });
  const loaded = await waitFor(page, 'loaded');
  assert.equal(loaded.blank, false);
  await page.click('#done');
  const again = await waitFor(page, 'submit');
  assert.equal(again.changed, false);
  assert.equal(again.result.text, first.text);
  assert.deepEqual(b64json(again.result.native).elements.map((e) => e.id).sort(), b64json(first.native).elements.map((e) => e.id).sort());
});

await test('diagram: scrolling and zooming are not edits', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native });
  await waitFor(page, 'loaded');
  await page.evaluate(() => window.excalidrawAPI.updateScene({ appState: { scrollX: 120, scrollY: -40, zoom: { value: 1.7 } } }));
  await page.waitForTimeout(3200); // longer than the draft delay: no checkpoint should follow a view change
  const drafts = await page.evaluate(() => window.__posted.filter((m) => m.type === 'draft').length);
  assert.equal(drafts, 0);
  await page.click('#done');
  assert.equal((await waitFor(page, 'submit')).changed, false);
});

await test('diagram: editing after reopen reports changed=true', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native });
  await waitFor(page, 'loaded');
  await drawFlow(page, 'Yes', 'No');
  const from = await count(page);
  await page.click('#done');
  const m = await waitFor(page, 'submit', from - 1);
  assert.equal(m.changed, true);
  assert.notEqual(m.result.native, first.native);
  assert.match(m.result.text, /Yes/);
});

await test('diagram: empty canvas -> empty=true, no svg/text', async (page) => {
  await openD(page);
  await loadBlank(page);
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.equal(m.result.empty, true);
  assert.equal(m.result.svg, '');
  assert.equal(m.result.text, '');
});

await test('diagram: deleting everything on a reopened diagram reports empty', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await page.click('#done');
  const first = (await waitFor(page, 'submit')).result;
  await page.reload();
  await waitFor(page, 'ready');
  await host(page, { type: 'load', native: first.native });
  await waitFor(page, 'loaded');
  await page.evaluate(() => window.excalidrawAPI.resetScene());
  await page.click('#done');
  const m = await waitFor(page, 'submit');
  assert.equal(m.result.empty, true);
  assert.equal(m.changed, true);
});

await test('diagram: draft checkpoint is posted after an edit', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  const d = await waitFor(page, 'draft');
  assert.equal(d.native_format, 'excalidraw');
  assert.equal(d.empty, false);
  assert.equal(b64json(d.native).type, 'excalidraw');
});

await test('diagram: snapshot command returns a full result without closing', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  await host(page, { type: 'snapshot', request_id: 'r1' });
  const m = await waitFor(page, 'snapshot_result');
  assert.equal(m.request_id, 'r1');
  assert.equal(m.result.empty, false);
  assert.match(m.result.svg, /<svg/);
});

await test('diagram: Escape belongs to the editor and does not open the close prompt', async (page) => {
  await openD(page);
  await loadBlank(page);
  await drawFlow(page);
  const from = await count(page);
  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  assert.equal(await page.evaluate(() => document.getElementById('modal').classList.contains('show')), false);
  assert.equal(await page.evaluate((f) => window.__posted.slice(f).some((m) => m.type === 'cancel'), from), false);
});

await test('diagram: request_close with unsaved work asks, then keep / save', async (page) => {
  await openD(page);
  await loadBlank(page);
  let from = await count(page);
  await host(page, { type: 'request_close' });
  await waitFor(page, 'cancel', from);
  await drawFlow(page);
  from = await count(page);
  await host(page, { type: 'request_close' });
  await page.waitForSelector('#modal.show');
  await page.click('#m-keep');
  await waitFor(page, 'close_aborted', from);
  await host(page, { type: 'request_close' });
  await page.waitForSelector('#modal.show');
  await page.click('#m-save');
  assert.equal((await waitFor(page, 'submit', from)).changed, true);
});

await test('diagram: garbage and foreign documents are errors, the editor stays usable', async (page) => {
  await openD(page);
  await host(page, { type: 'load', native: Buffer.from('not json at all').toString('base64') });
  assert.match((await waitFor(page, 'error')).message, /could not open/);
  const from = await count(page);
  await host(page, { type: 'load', native: Buffer.from('{"root":{"nodes":[]}}').toString('base64') }); // a KET file
  const e = await waitFor(page, 'error', from);
  assert.match(e.message, /not an Excalidraw document/);
  assert.notEqual(e.fatal, true);
  await loadBlank(page);
});

await browser.close();
server.close();
console.log(failures ? `\n${failures} FAILED` : '\nall passed');
process.exit(failures ? 1 : 0);
