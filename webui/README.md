# webui

The page the web host shows: a thin shell (Done / Cancel bar, drafts, close prompt) plus one adapter per editor. Details: `docs/briefs/webhost.md`.

    npm ci
    npm run build     # -> dist/ (copied to resources/web by build_webhost.ps1)
    npm test          # headless Chromium against dist/ (needs Playwright's Chromium)

Ketcher is pinned to 3.18.0. `vite.config.ts` carries two workarounds for Ketcher's ESM build in a browser (the `events` polyfill and a `require('raphael')` fix); re-check both when upgrading.
