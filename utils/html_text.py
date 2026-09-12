"""HTML-to-plain-text extraction for note text and search."""
from __future__ import annotations

import html
from html.parser import HTMLParser

_BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}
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
    if not content_html:
        return ""

    parser = _PlainTextExtractor()
    parser.feed(content_html)
    parser.close()
    text = html.unescape(parser.get_text())

    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).rstrip("\n")
