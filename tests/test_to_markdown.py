from quip_to_docmost.convert.to_markdown import html_to_markdown


def test_headings_and_paragraphs():
    md = html_to_markdown("<h1>Title</h1><p>Body text</p>")
    assert "# Title" in md
    assert "Body text" in md


def test_lists():
    md = html_to_markdown("<ul><li>one</li><li>two</li></ul>")
    assert "- one" in md
    assert "- two" in md


def test_empty_html_returns_empty_string():
    assert html_to_markdown("") == ""


def test_collapses_excess_blank_lines():
    md = html_to_markdown("<p>a</p><p></p><p></p><p>b</p>")
    assert "\n\n\n" not in md
