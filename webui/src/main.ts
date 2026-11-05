import { createBridge, type Message } from './bridge';
import { base64ToBytes, type ComponentAdapter } from './adapter';
import { createAdapter } from './adapters';

/**
 * The generic shell. It owns the Done / Cancel bar and the conversation with the
 * host; everything editor specific is behind a ComponentAdapter.
 *
 * page -> host : ready, loaded, draft, submit, cancel, snapshot_result, close_aborted, error
 * host -> page : load, snapshot, request_close
 */
const PROTOCOL = 1;
const DRAFT_DELAY_MS = 2500;

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const bridge = createBridge();
const doneBtn = $('done') as HTMLButtonElement;
const cancelBtn = $('cancel') as HTMLButtonElement;
const statusEl = $('status');
const modal = $('modal');

let adapter: ComponentAdapter | null = null;
let busy = false;
let loaded = false;
let draftTimer: number | undefined;
let lastDraft = '';

function setStatus(text: string, isError = false) {
  statusEl.textContent = text;
  statusEl.classList.toggle('error', isError);
}

function fail(where: string, e: unknown, fatal = false) {
  const message = `${where}: ${e instanceof Error ? e.message : String(e)}`;
  console.error(message);
  setStatus(message, true);
  bridge.post({ type: 'error', message, fatal });
}

async function submit() {
  if (!adapter || busy || !loaded) return;
  busy = true;
  doneBtn.disabled = true;
  setStatus('Saving…');
  try {
    const changed = await adapter.isDirty();
    const result = await adapter.exportAll();
    bridge.post({ type: 'submit', changed, result });
  } catch (e) {
    fail('export failed', e);
    doneBtn.disabled = false;
  } finally {
    busy = false;
  }
}

function cancel() {
  bridge.post({ type: 'cancel' });
}

async function requestClose() {
  if (!adapter || !loaded) return cancel();
  try {
    if (!(await adapter.isDirty())) return cancel();
  } catch {
    // If we cannot tell, ask the user rather than risk losing work.
  }
  modal.classList.add('show');
}

function scheduleDraft() {
  window.clearTimeout(draftTimer);
  draftTimer = window.setTimeout(async () => {
    if (!adapter || !loaded || busy) return;
    try {
      const n = await adapter.exportNative();
      if (n.native === lastDraft) return;
      lastDraft = n.native;
      bridge.post({ type: 'draft', native: n.native, native_format: n.native_format, empty: n.empty });
    } catch (e) {
      console.warn('draft failed', e);
    }
  }, DRAFT_DELAY_MS);
}

async function onMessage(m: Message) {
  if (!adapter) return;
  switch (m.type) {
    case 'load': {
      try {
        const b64 = typeof m.native === 'string' && m.native.length > 0 ? m.native : null;
        if (typeof m.title === 'string') $('title').textContent = m.title;
        await adapter.load(b64 ? base64ToBytes(b64) : null);
        loaded = true;
        doneBtn.disabled = false;
        setStatus('');
        bridge.post({ type: 'loaded', blank: b64 === null });
      } catch (e) {
        fail('could not open the document', e);
      }
      break;
    }
    case 'snapshot': {
      try {
        const result = await adapter.exportAll();
        bridge.post({ type: 'snapshot_result', request_id: m.request_id, result });
      } catch (e) {
        bridge.post({ type: 'snapshot_result', request_id: m.request_id, error: String(e) });
      }
      break;
    }
    case 'request_close':
      await requestClose();
      break;
  }
}

async function start() {
  const component = new URLSearchParams(location.search).get('component') ?? 'chemistry';
  try {
    adapter = await createAdapter(component);
    await adapter.mount($('root'));
    adapter.onChange(scheduleDraft);
  } catch (e) {
    fail('editor failed to start', e, true);
    return;
  }
  doneBtn.addEventListener('click', submit);
  cancelBtn.addEventListener('click', requestClose);
  $('m-save').addEventListener('click', () => { modal.classList.remove('show'); void submit(); });
  $('m-discard').addEventListener('click', () => { modal.classList.remove('show'); cancel(); });
  $('m-keep').addEventListener('click', () => { modal.classList.remove('show'); bridge.post({ type: 'close_aborted' }); });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && adapter?.escapeCloses !== false && !modal.classList.contains('show')) void requestClose();
  });
  bridge.onMessage((m) => void onMessage(m));
  bridge.post({ type: 'ready', protocol: PROTOCOL, component, editor_version: adapter.editorVersion });
}

void start();
