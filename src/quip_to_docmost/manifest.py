"""The on-disk migration manifest.

The manifest is the single source of truth for the export bundle. The ``extract``
phase writes it (the full space/folder/page tree plus per-page artifacts), and the
``load`` phase reads it and records Docmost IDs back into it. Because IDs and status
are persisted after every operation, both phases are resumable: re-running skips work
that is already done.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, Field

MANIFEST_NAME = "manifest.json"

# Page lifecycle status.
STATUS_PENDING = "pending"
STATUS_EXTRACTED = "extracted"
STATUS_LOADED = "loaded"
STATUS_ERROR = "error"

# Page kinds. "folder" is a structural container page (a Quip subfolder).
KIND_FOLDER = "folder"


class AssetRef(BaseModel):
    thread_id: str | None = None
    blob_id: str
    file: str  # path relative to the export dir
    filename: str
    content_type: str | None = None
    # Set after a successful Docmost upload so a resumed load skips re-uploading.
    docmost_attachment_id: str | None = None
    docmost_file_name: str | None = None

    @property
    def key(self) -> str:
        return f"{self.thread_id}/{self.blob_id}" if self.thread_id else self.blob_id


class PageNode(BaseModel):
    title: str
    kind: str = "document"
    quip_thread_id: str | None = None
    quip_folder_id: str | None = None  # set for folder nodes; used to resume folder IDs
    path: str = ""
    quip_link: str | None = None
    updated_usec: int | None = None

    html_file: str | None = None  # cleaned HTML used for loading (relative to export dir)
    markdown_file: str | None = None  # human-readable copy (relative to export dir)
    assets: list[AssetRef] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)  # exported docx/xlsx/pdf

    # load-phase bookkeeping
    docmost_page_id: str | None = None
    status: str = STATUS_PENDING
    error: str | None = None

    children: list[PageNode] = Field(default_factory=list)

    @property
    def is_folder(self) -> bool:
        return self.kind == KIND_FOLDER


class SpaceNode(BaseModel):
    name: str
    slug: str
    quip_folder_id: str
    docmost_space_id: str | None = None
    docmost_assets_page_id: str | None = None
    pages: list[PageNode] = Field(default_factory=list)


class Manifest(BaseModel):
    version: int = 1
    quip_user_id: str | None = None
    quip_user_name: str | None = None
    docmost_base_url: str | None = None
    spaces: list[SpaceNode] = Field(default_factory=list)

    def save(self, path: Path) -> None:
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Manifest:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def all_pages(self) -> Iterator[PageNode]:
        for space in self.spaces:
            yield from walk_pages(space.pages)

    def index_by_thread_id(self) -> dict[str, PageNode]:
        return {
            page.quip_thread_id: page
            for page in self.all_pages()
            if page.quip_thread_id is not None
        }


PageNode.model_rebuild()


def walk_pages(pages: list[PageNode]) -> Iterator[PageNode]:
    for page in pages:
        yield page
        yield from walk_pages(page.children)


def count_pages(pages: list[PageNode], *, include_folders: bool = False) -> int:
    return sum(1 for p in walk_pages(pages) if include_folders or not p.is_folder)
