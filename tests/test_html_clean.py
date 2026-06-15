from quip_to_docmost.convert.html_clean import (
    MARKER_ATTR,
    clean_and_mark,
    find_blob_refs,
    replace_asset_markers,
)

SAMPLE = (
    '<h1 id="abc" class="quip-h">Title</h1>'
    '<p data-section-style="0">Hello <b>world</b></p>'
    '<img src="/blob/THREAD123/BLOB456" alt="diagram">'
    '<img src="https://example.com/remote.png">'
)


def test_find_blob_refs_returns_thread_and_blob():
    assert find_blob_refs(SAMPLE) == [("THREAD123", "BLOB456")]


def test_find_blob_refs_deduplicates():
    html = '<img src="/blob/T/B"><img src="/blob/T/B">'
    assert find_blob_refs(html) == [("T", "B")]


def test_find_blob_refs_keeps_same_blob_id_from_different_threads():
    html = '<img src="/blob/T1/B"><img src="/blob/T2/B">'
    assert find_blob_refs(html) == [("T1", "B"), ("T2", "B")]


def test_clean_and_mark_marks_blob_images_and_strips_cruft():
    out = clean_and_mark(SAMPLE)
    assert f'{MARKER_ATTR}="THREAD123/BLOB456"' in out
    assert "/blob/THREAD123" not in out
    assert "data-section-style" not in out
    assert 'id="abc"' not in out
    assert 'class="quip-h"' not in out
    # external image is left untouched
    assert "https://example.com/remote.png" in out
    # textual content preserved
    assert "Hello" in out and "world" in out


def test_replace_asset_markers_rewrites_and_drops():
    marked = clean_and_mark(SAMPLE)
    resolved = replace_asset_markers(marked, lambda blob: f"local/{blob}.png")
    assert 'src="local/THREAD123/BLOB456.png"' in resolved

    dropped = replace_asset_markers(marked, lambda blob: None)
    assert MARKER_ATTR not in dropped
    assert "local/THREAD123/BLOB456" not in dropped
