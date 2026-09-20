# resources/mathlive/

The advanced (MathLive) equation editor, hosted inside WebView2
(implementation plan section 6).

- `index.html` -- the page loaded into the WebView2 view. Hosts a single
  `<math-field>`. Talks to Python only through the `qtwebview2` JS bridge
  (`window.qtwebview.api.get_initial_latex()` / `on_change(latex)`) --
  never through the RaTeX renderer, which MathLive knows nothing about.
- `vendor/` -- MathLive 0.110.0, bundled locally (MIT licensed, see
  `vendor/LICENSE.txt`) so the advanced editor works fully offline, with
  no dependency on a CDN. This is the same MathLive version the WebView2
  prototype validated.

## Updating MathLive

```sh
npm pack mathlive@<version>
tar -xzf mathlive-<version>.tgz
cp package/mathlive.min.js resources/mathlive/vendor/mathlive.min.js
cp package/fonts/*.woff2   resources/mathlive/vendor/fonts/
cp package/sounds/*.wav    resources/mathlive/vendor/sounds/
cp package/LICENSE.txt     resources/mathlive/vendor/LICENSE.txt
```

`mathlive.min.js` resolves its fonts/sounds relative to the *page*
(`./fonts/`, `./sounds/`), so keep `index.html` next to `vendor/`.
