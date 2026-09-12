"""A small, dependency-free HTML -> plain text helper.

QTextEdit's rich text is stored/loaded as HTML. For search and for
deriving a note's display name we only need a reasonable plain-text
approximation of that HTML, not a faithful re-render, so a small
stdlib-based parser is used here instead of pulling in a full HTML/DOM
dependency.

The extraction is line-aware: each block-level element (paragraph, list
item, heading, ...) becomes one line, matching how the note looks in the
editor and letting derive_display_name() work off of a real "first
line". A <br> is only treated as a line break when it separates two
pieces of text within the same block (a soft/shift+Enter break); a lone
<br> used by QTextEdit as filler for an empty paragraph contributes no
extra line, since the empty block already supplies one.
"""
from __future__ import annotations

import html
from html.parser import HTMLParser

_BLOCK_TAGS = {
    "p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr",
}

# Tags whose text content is not part of the document body and must be
# skipped entirely (QTextEdit's toHtml() embeds a <style> block in the
# <head> that would otherwise leak CSS text into the extracted content).
_IGNORE_TAGS = {"style", "script", "head", "title"}


class _PlainTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._block_count = 0
        self._ignore_depth = 0
        self._data_since_block_start = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _IGNORE_TAGS:
            self._ignore_depth += 1
            return
        if self._ignore_depth:
            return

        if tag in _BLOCK_TAGS:
            if self._block_count > 0:
                self._chunks.append("\n")
            self._block_count += 1
            self._data_since_block_start = False
        elif tag == "br":
            if self._data_since_block_start:
                self._chunks.append("\n")
                self._data_since_block_start = False

    def handle_startendtag(self, tag: str, attrs) -> None:
        # Self-closing tags such as <br/>: reuse the same logic as a
        # regular start tag (there is no meaningful end-tag behavior for
        # these as far as text extraction is concerned).
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _IGNORE_TAGS and self._ignore_depth:
            self._ignore_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._ignore_depth:
            return
        if data:
            self._data_since_block_start = True
        self._chunks.append(data)

    def get_text(self) -> str:
        return "".join(self._chunks)


def html_to_plain_text(content_html: str) -> str:
    """Convert note HTML into a plain-text approximation.

    Trailing whitespace is trimmed from each line, but line boundaries
    themselves (including a genuinely empty first line) are preserved,
    since the first line is significant for note naming.
    """
    if not content_html:
        return ""

    parser = _PlainTextExtractor()
    parser.feed(content_html)
    parser.close()
    text = html.unescape(parser.get_text())

    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).rstrip("\n")
