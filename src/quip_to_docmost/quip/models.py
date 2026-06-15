"""Pydantic models for the subset of the Quip API we consume.

All models allow extra fields so that Quip API additions never break parsing.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class QuipUser(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | None = None
    name: str | None = None
    emails: list[str] = Field(default_factory=list)
    private_folder_id: str | None = None
    desktop_folder_id: str | None = None
    archive_folder_id: str | None = None
    starred_folder_id: str | None = None
    trash_folder_id: str | None = None
    group_folder_ids: list[str] = Field(default_factory=list)
    shared_folder_ids: list[str] = Field(default_factory=list)

    def root_folders(self) -> list[tuple[str, str]]:
        """Top-level folders to migrate as ``(folder_id, fallback_label)`` pairs.

        Archive, starred and trash folders are intentionally excluded: starred is a
        view over documents that live elsewhere, and archive/trash are not content
        a user wants migrated.
        """
        roots: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(folder_id: str | None, label: str) -> None:
            if folder_id and folder_id not in seen:
                seen.add(folder_id)
                roots.append((folder_id, label))

        add(self.private_folder_id, "Private")
        add(self.desktop_folder_id, "Desktop")
        for i, folder_id in enumerate(self.shared_folder_ids, start=1):
            add(folder_id, f"Shared {i}")
        for i, folder_id in enumerate(self.group_folder_ids, start=1):
            add(folder_id, f"Group {i}")
        return roots


class QuipFolderMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str | None = None
    folder_type: str | None = None
    parent_id: str | None = None
    creator_id: str | None = None


class QuipFolder(BaseModel):
    model_config = ConfigDict(extra="allow")

    folder: QuipFolderMeta
    children: list[dict] = Field(default_factory=list)

    @property
    def id(self) -> str:
        return self.folder.id

    @property
    def title(self) -> str | None:
        return self.folder.title

    def child_folder_ids(self) -> list[str]:
        return [c["folder_id"] for c in self.children if isinstance(c, dict) and "folder_id" in c]

    def child_thread_ids(self) -> list[str]:
        return [c["thread_id"] for c in self.children if isinstance(c, dict) and "thread_id" in c]


class QuipThreadMeta(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str | None = None
    type: str | None = None  # "document" | "spreadsheet" | "slides" | "chat"
    link: str | None = None
    created_usec: int | None = None
    updated_usec: int | None = None
    author_id: str | None = None


class QuipThread(BaseModel):
    model_config = ConfigDict(extra="allow")

    thread: QuipThreadMeta
    html: str | None = None

    @property
    def id(self) -> str:
        return self.thread.id

    @property
    def title(self) -> str | None:
        return self.thread.title

    @property
    def type(self) -> str:
        return self.thread.type or "document"
