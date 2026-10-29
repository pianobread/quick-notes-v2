/**
 * The only file that knows how this page talks to the native web host.
 *
 * Messages are plain JSON objects with a string `type`. In WebView2 they travel
 * through `window.chrome.webview` (PostWebMessageAsJson / WebMessageAsJson), so
 * the host never has to parse anything but JSON. In a plain browser (dev, tests)
 * a `window.__qnBridge` object with the same two members can stand in.
 */
export type Message = { type: string; [key: string]: unknown };

export interface HostBridge {
  post(message: Message): void;
  onMessage(handler: (message: Message) => void): void;
}

interface WebView2Like {
  postMessage(message: unknown): void;
  addEventListener(name: 'message', handler: (event: { data: unknown }) => void): void;
}

export function createBridge(): HostBridge {
  const w = window as unknown as {
    chrome?: { webview?: WebView2Like };
    __qnBridge?: HostBridge;
  };
  if (w.chrome?.webview) {
    const wv = w.chrome.webview;
    return {
      post: (m) => wv.postMessage(m),
      onMessage: (h) =>
        wv.addEventListener('message', (e) => {
          const data = typeof e.data === 'string' ? safeParse(e.data) : e.data;
          if (data && typeof data === 'object' && typeof (data as Message).type === 'string') {
            h(data as Message);
          }
        }),
    };
  }
  if (w.__qnBridge) return w.__qnBridge;
  // No host at all (page opened by hand): log so it is obvious in dev tools.
  return {
    post: (m) => console.log('[bridge:post]', m),
    onMessage: () => console.warn('[bridge] no host attached; open this page through the web host'),
  };
}

function safeParse(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
