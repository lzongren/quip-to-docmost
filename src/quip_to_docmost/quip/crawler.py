"""Recursively walk a user's Quip folder tree into a plan of spaces and pages.

Only folder metadata is fetched here (cheap); thread bodies are downloaded later
during extraction. Threads are de-duplicated across the whole tree so a document
shared into multiple folders is migrated exactly once.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from quip_to_docmost.log import get_logger
from quip_to_docmost.quip.client import QuipClient
from quip_to_docmost.quip.models import QuipUser

log = get_logger(__name__)


@dataclass
class FolderNode:
    id: str
    title: str
    subfolders: list[FolderNode] = field(default_factory=list)
    thread_ids: list[str] = field(default_factory=list)


@dataclass
class SpacePlan:
    """A top-level Quip folder, destined to become a Docmost space."""

    name: str
    quip_folder_id: str
    root: FolderNode


def count_threads(node: FolderNode) -> int:
    return len(node.thread_ids) + sum(count_threads(child) for child in node.subfolders)


class QuipCrawler:
    def __init__(self, client: QuipClient) -> None:
        self._client = client
        self._visited_folders: set[str] = set()
        self._visited_threads: set[str] = set()
        self.user: QuipUser | None = None

    def crawl(self) -> list[SpacePlan]:
        user = self._client.get_authenticated_user()
        self.user = user
        log.info("Authenticated to Quip as %s", user.name or user.id or "unknown user")

        plans: list[SpacePlan] = []
        for folder_id, label in user.root_folders():
            node = self._crawl_folder(folder_id, label)
            if node is None:
                continue
            plans.append(SpacePlan(name=node.title or label, quip_folder_id=folder_id, root=node))
        return plans

    def _crawl_folder(self, folder_id: str, fallback_label: str) -> FolderNode | None:
        if folder_id in self._visited_folders:
            return None
        self._visited_folders.add(folder_id)

        try:
            folder = self._client.get_folder(folder_id)
        except httpx.HTTPStatusError as exc:
            log.warning(
                "Skipping inaccessible folder %s (HTTP %s)",
                folder_id,
                exc.response.status_code,
            )
            return None

        node = FolderNode(id=folder_id, title=folder.title or fallback_label)

        for thread_id in folder.child_thread_ids():
            if thread_id in self._visited_threads:
                continue
            self._visited_threads.add(thread_id)
            node.thread_ids.append(thread_id)

        for child_id in folder.child_folder_ids():
            child = self._crawl_folder(child_id, "Untitled folder")
            if child is not None:
                node.subfolders.append(child)

        return node
