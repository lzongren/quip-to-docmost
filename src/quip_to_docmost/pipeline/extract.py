"""Extract phase: download a Quip account into a local, portable export bundle.

Layout of the export bundle::

    export/
      manifest.json                      # the full plan + per-page state
      content/<space-slug>/...           # cleaned .html (+ readable .md) mirroring folders
      content/<space-slug>/<doc>.assets/ # images downloaded from Quip blobs
      exports/<thread-id>.<ext>          # original docx/xlsx/pdf (only with --originals)
"""

from __future__ import annotations

from pathlib import Path

import httpx
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

from quip_to_docmost.config import Settings
from quip_to_docmost.convert.html_clean import (
    asset_key,
    clean_and_mark,
    find_blob_refs,
    replace_asset_markers,
)
from quip_to_docmost.convert.to_markdown import html_to_markdown
from quip_to_docmost.log import get_logger
from quip_to_docmost.manifest import (
    MANIFEST_NAME,
    STATUS_ERROR,
    STATUS_EXTRACTED,
    STATUS_LOADED,
    STATUS_PENDING,
    AssetRef,
    Manifest,
    PageNode,
    SpaceNode,
)
from quip_to_docmost.quip.client import QuipClient
from quip_to_docmost.quip.crawler import FolderNode, QuipCrawler
from quip_to_docmost.util import (
    clamp_space_name,
    ext_from_content_type,
    safe_filename,
    slugify_alnum,
    unique_name,
    unique_slug,
)

log = get_logger(__name__)

_EXPORT_FORMAT_BY_KIND = {"document": "docx", "spreadsheet": "xlsx", "slides": "pdf"}
_SAVE_EVERY = 10


class Extractor:
    def __init__(self, client: QuipClient, settings: Settings) -> None:
        self._client = client
        self._settings = settings
        self._export_dir = settings.export_dir
        self._content_dir = self._export_dir / "content"
        self._exports_dir = self._export_dir / "exports"
        self._manifest_path = self._export_dir / MANIFEST_NAME
        self._originals = False
        self._taken_by_dir: dict[Path, set[str]] = {}

    # -- public --------------------------------------------------------------

    def run(
        self, *, resume: bool = True, limit: int | None = None, originals: bool = False
    ) -> Manifest:
        self._originals = originals
        self._export_dir.mkdir(parents=True, exist_ok=True)

        previous = self._load_previous(resume)
        prev_threads = previous.index_by_thread_id() if previous else {}
        prev_spaces = {s.quip_folder_id: s for s in previous.spaces} if previous else {}
        prev_folders = (
            {p.quip_folder_id: p for p in previous.all_pages() if p.is_folder and p.quip_folder_id}
            if previous
            else {}
        )

        crawler = QuipCrawler(self._client)
        plans = crawler.crawl()
        user = crawler.user

        manifest = Manifest(
            quip_user_id=getattr(user, "id", None),
            quip_user_name=getattr(user, "name", None),
            docmost_base_url=self._settings.docmost_base_url or None,
        )

        space_slugs: set[str] = set()
        for plan in plans:
            prev_space = prev_spaces.get(plan.quip_folder_id)
            preferred = prev_space.slug if prev_space else slugify_alnum(plan.name)
            space = SpaceNode(
                name=clamp_space_name(plan.name),
                slug=unique_slug(preferred, space_slugs),
                quip_folder_id=plan.quip_folder_id,
                docmost_space_id=prev_space.docmost_space_id if prev_space else None,
                docmost_assets_page_id=prev_space.docmost_assets_page_id if prev_space else None,
            )
            space.pages = self._build_pages(plan.root, plan.name, prev_threads, prev_folders)
            manifest.spaces.append(space)

        all_docs = [p for p in manifest.all_pages() if not p.is_folder]
        pending = [p for p in all_docs if p.status == STATUS_PENDING]
        log.info(
            "Planned %d space(s); %d document(s) total, %d to extract, %d already extracted.",
            len(manifest.spaces),
            len(all_docs),
            len(pending),
            len(all_docs) - len(pending),
        )

        # Persist the skeleton immediately so an interrupted run is still resumable.
        manifest.save(self._manifest_path)

        self._extract_all(manifest, limit)
        manifest.save(self._manifest_path)
        log.info("Extraction complete. Bundle written to %s", self._export_dir)
        return manifest

    # -- planning ------------------------------------------------------------

    def _load_previous(self, resume: bool) -> Manifest | None:
        if not (resume and self._manifest_path.exists()):
            return None
        try:
            return Manifest.load(self._manifest_path)
        except Exception as exc:
            log.warning("Could not read existing manifest (%s); starting fresh.", exc)
            return None

    def _build_pages(
        self,
        folder: FolderNode,
        path_prefix: str,
        prev_threads: dict[str, PageNode],
        prev_folders: dict[str, PageNode],
    ) -> list[PageNode]:
        pages: list[PageNode] = []

        for thread_id in folder.thread_ids:
            pages.append(self._thread_node(thread_id, path_prefix, prev_threads))

        for sub in folder.subfolders:
            sub_path = f"{path_prefix}/{sub.title}"
            folder_node = PageNode(
                title=sub.title, kind="folder", path=sub_path, quip_folder_id=sub.id
            )
            # Preserve the Docmost id across re-runs so folders are not duplicated.
            prev = prev_folders.get(sub.id)
            if prev is not None:
                folder_node.docmost_page_id = prev.docmost_page_id
                folder_node.status = prev.status
            folder_node.children = self._build_pages(sub, sub_path, prev_threads, prev_folders)
            pages.append(folder_node)

        return pages

    def _thread_node(
        self,
        thread_id: str,
        path_prefix: str,
        prev_threads: dict[str, PageNode],
    ) -> PageNode:
        prev = prev_threads.get(thread_id)
        if (
            prev is not None
            and prev.status in (STATUS_EXTRACTED, STATUS_LOADED)
            and prev.html_file
            and (self._export_dir / prev.html_file).exists()
        ):
            node = prev.model_copy(deep=True)
            node.children = []
            node.path = f"{path_prefix}/{node.title}"
            return node
        return PageNode(
            title=thread_id,
            kind="document",
            quip_thread_id=thread_id,
            path=f"{path_prefix}/{thread_id}",
            status=STATUS_PENDING,
        )

    def _plan_disk(self, space: SpaceNode) -> list[tuple[PageNode, Path]]:
        """Map every document page to its on-disk directory, reserving folder/file names."""
        docs: list[tuple[PageNode, Path]] = []

        def recurse(pages: list[PageNode], disk_dir: Path) -> None:
            names = self._taken_by_dir.setdefault(disk_dir, set())
            for node in pages:
                if node.is_folder:
                    dirname = unique_name(safe_filename(node.title), names)
                    recurse(node.children, disk_dir / dirname)
                elif node.html_file:
                    names.add(Path(node.html_file).stem)
            for node in pages:
                if not node.is_folder:
                    docs.append((node, disk_dir))

        recurse(space.pages, self._content_dir / space.slug)
        return docs

    # -- extraction ----------------------------------------------------------

    def _extract_all(self, manifest: Manifest, limit: int | None) -> None:
        docs: list[tuple[PageNode, Path]] = []
        for space in manifest.spaces:
            docs.extend(self._plan_disk(space))

        todo = [(n, d) for (n, d) in docs if n.status not in (STATUS_EXTRACTED, STATUS_LOADED)]
        if limit is not None:
            todo = todo[:limit]
        if not todo:
            return

        processed = 0
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
        ) as progress:
            task = progress.add_task("Extracting documents", total=len(todo))
            for node, disk_dir in todo:
                names = self._taken_by_dir.setdefault(disk_dir, set())
                try:
                    self._extract_thread(node, disk_dir, names)
                except Exception as exc:
                    node.status = STATUS_ERROR
                    node.error = str(exc)
                    log.warning("Failed to extract thread %s: %s", node.quip_thread_id, exc)
                processed += 1
                progress.advance(task)
                if processed % _SAVE_EVERY == 0:
                    manifest.save(self._manifest_path)

    def _extract_thread(self, node: PageNode, disk_dir: Path, names: set[str]) -> None:
        thread_id = node.quip_thread_id
        assert thread_id is not None
        thread = self._client.get_thread(thread_id)

        node.title = thread.title or "Untitled"
        node.kind = thread.type
        node.quip_link = thread.thread.link
        node.updated_usec = thread.thread.updated_usec

        stem = unique_name(safe_filename(node.title), names)
        disk_dir.mkdir(parents=True, exist_ok=True)
        html = thread.html or ""

        node.assets = self._download_assets(html, disk_dir, stem)

        cleaned = clean_and_mark(html)
        html_path = disk_dir / f"{stem}.html"
        html_path.write_text(cleaned, encoding="utf-8")
        node.html_file = str(html_path.relative_to(self._export_dir))

        local_by_marker = {a.key: f"{stem}.assets/{a.filename}" for a in node.assets}
        md_html = replace_asset_markers(cleaned, local_by_marker.get)
        md_path = disk_dir / f"{stem}.md"
        md_path.write_text(html_to_markdown(md_html), encoding="utf-8")
        node.markdown_file = str(md_path.relative_to(self._export_dir))

        if self._originals:
            self._export_original(node, thread_id)

        node.status = STATUS_EXTRACTED
        node.error = None

    def _download_assets(self, html: str, disk_dir: Path, stem: str) -> list[AssetRef]:
        refs = find_blob_refs(html)
        if not refs:
            return []

        asset_dir = disk_dir / f"{stem}.assets"
        asset_dir.mkdir(parents=True, exist_ok=True)
        assets: list[AssetRef] = []
        for thread_id, blob_id in refs:
            try:
                data, content_type = self._client.get_blob(thread_id, blob_id)
            except httpx.HTTPStatusError as exc:
                log.warning(
                    "Skipping image %s/%s (HTTP %s)", thread_id, blob_id, exc.response.status_code
                )
                continue
            filename = (
                f"{asset_key(thread_id, blob_id).replace('/', '-')}"
                f"{ext_from_content_type(content_type)}"
            )
            (asset_dir / filename).write_bytes(data)
            assets.append(
                AssetRef(
                    thread_id=thread_id,
                    blob_id=blob_id,
                    file=str((asset_dir / filename).relative_to(self._export_dir)),
                    filename=filename,
                    content_type=content_type,
                )
            )
        return assets

    def _export_original(self, node: PageNode, thread_id: str) -> None:
        fmt = _EXPORT_FORMAT_BY_KIND.get(node.kind, "docx")
        try:
            data = self._client.export_thread(thread_id, fmt)
        except httpx.HTTPStatusError as exc:
            log.warning(
                "Could not export %s as %s (HTTP %s)", thread_id, fmt, exc.response.status_code
            )
            return
        self._exports_dir.mkdir(parents=True, exist_ok=True)
        path = self._exports_dir / f"{thread_id}.{fmt}"
        path.write_bytes(data)
        node.attachments = [str(path.relative_to(self._export_dir))]
