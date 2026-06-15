"""End-to-end test of the load pipeline against a mocked Docmost server."""

import json

import httpx

from quip_to_docmost.config import Settings
from quip_to_docmost.docmost.client import DocmostClient
from quip_to_docmost.manifest import (
    STATUS_EXTRACTED,
    STATUS_LOADED,
    AssetRef,
    Manifest,
    PageNode,
    SpaceNode,
)
from quip_to_docmost.pipeline.load import Loader


def _build_bundle(tmp_path) -> Manifest:
    content = tmp_path / "content" / "space"
    (content / "Sub").mkdir(parents=True)
    (content / "Doc.assets").mkdir(parents=True)
    (content / "Doc.html").write_text('<p>hi</p><img data-q2d-asset="T1/BLOB1" alt="pic">')
    (content / "Sub" / "Child.html").write_text("<p>child body</p>")
    (content / "Doc.assets" / "BLOB1.png").write_bytes(b"\x89PNG-bytes")

    doc = PageNode(
        title="Doc",
        kind="document",
        quip_thread_id="T1",
        html_file="content/space/Doc.html",
        assets=[
            AssetRef(
                thread_id="T1",
                blob_id="BLOB1",
                file="content/space/Doc.assets/BLOB1.png",
                filename="BLOB1.png",
                content_type="image/png",
            )
        ],
        status=STATUS_EXTRACTED,
    )
    child = PageNode(
        title="Child",
        kind="document",
        quip_thread_id="T2",
        html_file="content/space/Sub/Child.html",
        status=STATUS_EXTRACTED,
    )
    folder = PageNode(title="Sub", kind="folder", children=[child])
    space = SpaceNode(name="Space", slug="space", quip_folder_id="F1", pages=[doc, folder])
    return Manifest(spaces=[space])


def _mock_docmost(creates: list[dict], uploads: list[dict] | None = None):
    counters = {"space": 0, "page": 0, "att": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/auth/login":
            return httpx.Response(200, headers={"set-cookie": "authToken=t; Path=/"})
        if path == "/api/spaces/":
            return httpx.Response(200, json={"data": {"items": []}, "success": True, "status": 200})
        if path == "/api/spaces/create":
            counters["space"] += 1
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "data": {"id": f"space{counters['space']}", "slug": body["slug"]},
                    "success": True,
                    "status": 200,
                },
            )
        if path == "/api/pages/create":
            counters["page"] += 1
            page_id = f"page{counters['page']}"
            body = json.loads(request.content)
            creates.append({**body, "id": page_id})
            return httpx.Response(
                200, json={"data": {"id": page_id}, "success": True, "status": 200}
            )
        if path == "/api/files/upload":
            counters["att"] += 1
            att_id = f"att{counters['att']}"
            if uploads is not None:
                uploads.append({"id": att_id})
            return httpx.Response(200, json={"id": att_id, "fileName": "BLOB1.png"})
        return httpx.Response(404, json={"message": f"unhandled {path}"})

    return handler


def test_load_creates_spaces_pages_images_and_hierarchy(tmp_path):
    manifest = _build_bundle(tmp_path)
    creates: list[dict] = []

    inner = httpx.Client(
        base_url="https://docmost.example/api/",
        transport=httpx.MockTransport(_mock_docmost(creates)),
    )
    client = DocmostClient(
        base_url="https://docmost.example/api",
        email="admin@example.com",
        password="secret",
        client=inner,
    )
    settings = Settings(
        export_dir=tmp_path,
        docmost_base_url="https://docmost.example",
        docmost_email="admin@example.com",
        docmost_password="secret",
    )

    stats = Loader(client, settings).run(manifest)

    # space + assets-page + Doc + Sub + Child
    assert stats["spaces"] == 1
    assert stats["images"] == 1
    assert stats["errors"] == 0

    space = manifest.spaces[0]
    assert space.docmost_space_id == "space1"
    assert space.docmost_assets_page_id is not None

    by_title = {c.get("title"): c for c in creates}

    # Hierarchy: Child's parent is the Sub folder page.
    assert by_title["Child"]["parentPageId"] == by_title["Sub"]["id"]
    assert "parentPageId" not in by_title["Doc"]  # top-level

    # Image was uploaded and embedded with a Docmost attachment URL + id.
    doc_content = by_title["Doc"]["content"]
    assert "/api/files/att1/BLOB1.png" in doc_content
    assert 'data-attachment-id="att1"' in doc_content
    assert "data-q2d-asset" not in doc_content

    # Manifest is updated for resume.
    doc_node = manifest.index_by_thread_id()["T1"]
    assert doc_node.status == STATUS_LOADED
    assert doc_node.docmost_page_id is not None


def test_dry_run_does_not_require_docmost_client(tmp_path):
    manifest = _build_bundle(tmp_path)
    settings = Settings(export_dir=tmp_path)

    stats = Loader(None, settings).run(manifest, dry_run=True)

    assert stats == {"spaces": 1, "pages": 2, "images": 1, "folders": 1}


def test_load_is_resumable(tmp_path):
    """Pages that already have a docmost_page_id are skipped on a second run."""
    manifest = _build_bundle(tmp_path)
    creates: list[dict] = []
    inner = httpx.Client(
        base_url="https://docmost.example/api/",
        transport=httpx.MockTransport(_mock_docmost(creates)),
    )
    client = DocmostClient(
        base_url="https://docmost.example/api",
        email="a@example.com",
        password="secret",
        client=inner,
    )
    settings = Settings(
        export_dir=tmp_path,
        docmost_base_url="https://docmost.example",
        docmost_email="a@example.com",
        docmost_password="secret",
    )

    Loader(client, settings).run(manifest)
    first_round = len(creates)
    assert first_round > 0

    # Re-load the manifest from disk (as a fresh run would) and load again.
    reloaded = Manifest.load(tmp_path / "manifest.json")
    creates.clear()
    stats = Loader(client, settings).run(reloaded)

    assert creates == []  # nothing re-created
    assert stats["pages"] == 0
    assert stats["skipped"] >= 3


def test_load_does_not_reupload_images_on_resume(tmp_path):
    """A page retried after a mid-create failure must reuse its already-uploaded image."""
    manifest = _build_bundle(tmp_path)
    creates: list[dict] = []
    uploads: list[dict] = []
    inner = httpx.Client(
        base_url="https://docmost.example/api/",
        transport=httpx.MockTransport(_mock_docmost(creates, uploads)),
    )
    client = DocmostClient(
        base_url="https://docmost.example/api",
        email="a@example.com",
        password="secret",
        client=inner,
    )
    settings = Settings(
        export_dir=tmp_path,
        docmost_base_url="https://docmost.example",
        docmost_email="a@example.com",
        docmost_password="secret",
    )

    Loader(client, settings).run(manifest)
    assert len(uploads) == 1  # uploaded once

    # Simulate "upload succeeded but the page create failed": drop the page id but
    # keep the recorded attachment id, then resume.
    reloaded = Manifest.load(tmp_path / "manifest.json")
    doc = reloaded.index_by_thread_id()["T1"]
    assert doc.assets[0].docmost_attachment_id == "att1"  # id was persisted
    doc.docmost_page_id = None
    doc.status = STATUS_EXTRACTED
    creates.clear()
    Loader(client, settings).run(reloaded)

    assert len(uploads) == 1  # NOT re-uploaded
    new_doc = next(c for c in creates if c.get("title") == "Doc")
    assert "/api/files/att1/BLOB1.png" in new_doc["content"]


def test_load_resolves_same_blob_id_from_different_threads(tmp_path):
    content = tmp_path / "content" / "space"
    content.mkdir(parents=True)
    (content / "Doc.html").write_text(
        '<img data-q2d-asset="T1/SAME"><img data-q2d-asset="T2/SAME">'
    )
    manifest = Manifest(
        spaces=[
            SpaceNode(
                name="Space",
                slug="space",
                quip_folder_id="F1",
                docmost_space_id="space1",
                docmost_assets_page_id="assets1",
                pages=[
                    PageNode(
                        title="Doc",
                        kind="document",
                        quip_thread_id="DOC",
                        html_file="content/space/Doc.html",
                        assets=[
                            AssetRef(
                                thread_id="T1",
                                blob_id="SAME",
                                file="content/space/t1.png",
                                filename="t1.png",
                                docmost_attachment_id="att1",
                                docmost_file_name="t1.png",
                            ),
                            AssetRef(
                                thread_id="T2",
                                blob_id="SAME",
                                file="content/space/t2.png",
                                filename="t2.png",
                                docmost_attachment_id="att2",
                                docmost_file_name="t2.png",
                            ),
                        ],
                        status=STATUS_EXTRACTED,
                    )
                ],
            )
        ]
    )
    creates: list[dict] = []
    inner = httpx.Client(
        base_url="https://docmost.example/api/",
        transport=httpx.MockTransport(_mock_docmost(creates)),
    )
    client = DocmostClient(
        base_url="https://docmost.example/api",
        email="a@example.com",
        password="secret",
        client=inner,
    )
    settings = Settings(
        export_dir=tmp_path,
        docmost_base_url="https://docmost.example",
        docmost_email="a@example.com",
        docmost_password="secret",
    )

    Loader(client, settings).run(manifest)

    doc_content = creates[0]["content"]
    assert "/api/files/att1/t1.png" in doc_content
    assert "/api/files/att2/t2.png" in doc_content
