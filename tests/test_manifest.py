from quip_to_docmost.manifest import (
    KIND_FOLDER,
    STATUS_EXTRACTED,
    Manifest,
    PageNode,
    SpaceNode,
    count_pages,
    walk_pages,
)


def _sample_manifest() -> Manifest:
    doc = PageNode(title="Doc A", quip_thread_id="T1", status=STATUS_EXTRACTED)
    nested = PageNode(title="Nested", quip_thread_id="T2")
    folder = PageNode(title="Folder", kind=KIND_FOLDER, children=[nested])
    space = SpaceNode(name="Private", slug="private", quip_folder_id="F1", pages=[doc, folder])
    return Manifest(quip_user_id="U1", spaces=[space])


def test_walk_pages_visits_all_nodes():
    manifest = _sample_manifest()
    titles = {p.title for p in walk_pages(manifest.spaces[0].pages)}
    assert titles == {"Doc A", "Folder", "Nested"}


def test_count_pages_excludes_folders_by_default():
    manifest = _sample_manifest()
    pages = manifest.spaces[0].pages
    assert count_pages(pages) == 2  # Doc A + Nested
    assert count_pages(pages, include_folders=True) == 3


def test_index_by_thread_id():
    manifest = _sample_manifest()
    index = manifest.index_by_thread_id()
    assert set(index) == {"T1", "T2"}
    assert index["T1"].title == "Doc A"


def test_round_trip_save_load(tmp_path):
    manifest = _sample_manifest()
    path = tmp_path / "manifest.json"
    manifest.save(path)
    loaded = Manifest.load(path)
    assert loaded.quip_user_id == "U1"
    assert loaded.spaces[0].pages[1].children[0].title == "Nested"
    assert loaded.spaces[0].pages[0].status == STATUS_EXTRACTED
