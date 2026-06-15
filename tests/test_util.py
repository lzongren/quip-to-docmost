from quip_to_docmost.util import (
    clamp_space_name,
    ext_from_content_type,
    safe_filename,
    slugify_alnum,
    unique_name,
    unique_slug,
)


def test_slugify_alnum_strips_non_alphanumeric():
    assert slugify_alnum("My Shared Folder!") == "mysharedfolder"
    assert slugify_alnum("Café résumé") == "caferesume"


def test_slugify_alnum_enforces_minimum_length():
    assert len(slugify_alnum("")) >= 2
    assert len(slugify_alnum("x")) >= 2


def test_safe_filename_replaces_separators_and_illegal_chars():
    assert safe_filename("a/b:c") == "a-b_c"
    assert safe_filename("") == "untitled"
    assert safe_filename("   ...   ") == "untitled"


def test_ext_from_content_type():
    assert ext_from_content_type("image/png") == ".png"
    assert ext_from_content_type("image/jpeg") == ".jpg"
    assert ext_from_content_type(None) == ".bin"
    assert ext_from_content_type("application/x-unknown-xyz") == ".bin"


def test_unique_name_appends_hyphenated_counter():
    taken: set[str] = set()
    assert unique_name("doc", taken) == "doc"
    assert unique_name("doc", taken) == "doc-2"
    assert unique_name("doc", taken) == "doc-3"


def test_unique_slug_appends_bare_counter():
    taken: set[str] = set()
    assert unique_slug("private", taken) == "private"
    assert unique_slug("private", taken) == "private2"
    assert "private" in taken and "private2" in taken


def test_clamp_space_name():
    assert clamp_space_name("Engineering") == "Engineering"
    assert len(clamp_space_name("a")) >= 2
    assert clamp_space_name("") == "Quip Space"
    assert len(clamp_space_name("x" * 200)) == 100
