from utils.html_text import html_to_plain_text


def test_strips_tags_and_style_block():
    content_html = (
        "<html><head><style>p, li { white-space: pre-wrap; }</style></head>"
        "<body><p>Hello world</p><p>Second line</p></body></html>"
    )
    text = html_to_plain_text(content_html)
    assert text.splitlines()[0] == "Hello world"
    assert "white-space" not in text


def test_empty_first_paragraph_yields_empty_first_line():
    content_html = "<body><p><br /></p><p>Second line</p></body>"
    text = html_to_plain_text(content_html)
    lines = text.splitlines()
    assert lines[0] == ""
    assert lines[1] == "Second line"


def test_soft_break_within_paragraph_is_preserved():
    content_html = "<body><p>Line A<br />Line B</p></body>"
    text = html_to_plain_text(content_html)
    assert text.splitlines() == ["Line A", "Line B"]


def test_plain_string_without_tags():
    assert html_to_plain_text("just text") == "just text"


def test_empty_input():
    assert html_to_plain_text("") == ""


def test_html_entities_are_unescaped():
    assert html_to_plain_text("<p>Tom &amp; Jerry</p>") == "Tom & Jerry"
