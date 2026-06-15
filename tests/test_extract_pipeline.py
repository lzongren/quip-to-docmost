"""End-to-end test of the extract pipeline against a fake Quip client.

Covers the logic the unit tests don't: folder-dir vs doc-stem name collisions,
asset download + marker rewrite, manifest skeleton, and resume.
"""

from quip_to_docmost.config import Settings
from quip_to_docmost.manifest import STATUS_EXTRACTED, Manifest
from quip_to_docmost.pipeline.extract import Extractor
from quip_to_docmost.quip.models import QuipFolder, QuipThread, QuipUser

FOLDERS = {
    "root": {
        "folder": {"id": "root", "title": "Private"},
        "children": [{"thread_id": "T1"}, {"thread_id": "T2"}, {"folder_id": "sub"}],
    },
    "sub": {
        "folder": {"id": "sub", "title": "Sub"},
        "children": [{"thread_id": "T3"}],
    },
}
THREADS = {
    # T1's title collides with the "Sub" subfolder's directory name.
    "T1": {"thread": {"id": "T1", "title": "Sub", "type": "document"}, "html": "<p>doc one</p>"},
    "T2": {
        "thread": {"id": "T2", "title": "Picture", "type": "document"},
        "html": '<p>see</p><img src="/blob/T2/BLOB9">',
    },
    "T3": {"thread": {"id": "T3", "title": "Child", "type": "document"}, "html": "<p>child</p>"},
}


class FakeQuipClient:
    def __init__(self) -> None:
        self.thread_calls: list[str] = []

    def get_authenticated_user(self) -> QuipUser:
        return QuipUser(id="U1", name="Alice", private_folder_id="root")

    def get_folder(self, folder_id: str) -> QuipFolder:
        return QuipFolder.model_validate(FOLDERS[folder_id])

    def get_thread(self, thread_id: str) -> QuipThread:
        self.thread_calls.append(thread_id)
        return QuipThread.model_validate(THREADS[thread_id])

    def get_blob(self, thread_id: str, blob_id: str) -> tuple[bytes, str]:
        return b"PNGDATA", "image/png"


def _settings(tmp_path) -> Settings:
    return Settings(export_dir=tmp_path)


def test_extract_writes_bundle_and_resolves_name_collision(tmp_path):
    client = FakeQuipClient()
    manifest = Extractor(client, _settings(tmp_path)).run()

    assert client.thread_calls == ["T3", "T1", "T2"]
    assert [s.name for s in manifest.spaces] == ["Private"]
    assert manifest.spaces[0].slug == "private"

    by_id = manifest.index_by_thread_id()

    # Collision: doc "Sub" must not clash with the "Sub/" subfolder directory.
    assert by_id["T1"].html_file.endswith("Sub-2.html")
    assert (tmp_path / "content" / "private" / "Sub").is_dir()
    assert (tmp_path / "content" / "private" / "Sub" / "Child.html").exists()

    # Every document was extracted and persisted.
    assert all(by_id[t].status == STATUS_EXTRACTED for t in ("T1", "T2", "T3"))
    assert (tmp_path / "manifest.json").exists()


def test_extract_downloads_and_marks_images(tmp_path):
    client = FakeQuipClient()
    manifest = Extractor(client, _settings(tmp_path)).run()

    picture = manifest.index_by_thread_id()["T2"]
    assert len(picture.assets) == 1
    asset = picture.assets[0]
    assert asset.thread_id == "T2"
    assert asset.blob_id == "BLOB9"
    assert asset.filename == "T2-BLOB9.png"
    assert (tmp_path / asset.file).read_bytes() == b"PNGDATA"

    html = (tmp_path / picture.html_file).read_text()
    assert 'data-q2d-asset="T2/BLOB9"' in html
    assert "/blob/T2" not in html


def test_extract_resume_preserves_folder_docmost_ids(tmp_path):
    """Folder Docmost IDs must survive re-extraction, or load duplicates folders."""
    Extractor(FakeQuipClient(), _settings(tmp_path)).run()

    # Simulate a load having assigned a Docmost id to the "Sub" folder.
    path = tmp_path / "manifest.json"
    manifest = Manifest.load(path)
    sub = next(p for p in manifest.all_pages() if p.is_folder and p.quip_folder_id == "sub")
    sub.docmost_page_id = "FOLDER-XYZ"
    manifest.save(path)

    Extractor(FakeQuipClient(), _settings(tmp_path)).run(resume=True)

    reloaded = Manifest.load(path)
    sub_after = next(p for p in reloaded.all_pages() if p.is_folder and p.quip_folder_id == "sub")
    assert sub_after.docmost_page_id == "FOLDER-XYZ"


def test_extract_resume_skips_already_extracted(tmp_path):
    Extractor(FakeQuipClient(), _settings(tmp_path)).run()

    second = FakeQuipClient()
    Extractor(second, _settings(tmp_path)).run(resume=True)

    # Crawl still happens, but no thread bodies are re-fetched.
    assert second.thread_calls == []

    reloaded = Manifest.load(tmp_path / "manifest.json")
    assert all(p.status == STATUS_EXTRACTED for p in reloaded.all_pages() if not p.is_folder)
