"""Load phase: push an export bundle into Docmost.

Strategy (chosen to be robust against Docmost's collaborative editing internals):

* Each top-level Quip folder becomes a Docmost **space**; nested folders become
  container pages, preserving the tree via ``parentPageId``.
* Page content is sent as HTML to ``pages/create`` with ``format=html`` so Docmost
  performs the ProseMirror + Yjs conversion server-side in a single call.
* Images can only be uploaded against an existing page and get a server-assigned id,
  so each space gets one "Quip Imported Assets" page that owns the uploaded images;
  documents then reference those attachment URLs directly in their create payload.
  (Updating content after creation goes through the Yjs gateway and is unreliable
  headless, so we deliberately avoid it.)

Docmost IDs are written back to the manifest after every operation, so the load is
resumable: re-running skips anything that already has a ``docmost_page_id``.
"""

from __future__ import annotations

from bs4 import BeautifulSoup
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)

from quip_to_docmost.config import Settings
from quip_to_docmost.convert.html_clean import MARKER_ATTR
from quip_to_docmost.docmost.client import DocmostClient, DocmostError
from quip_to_docmost.log import get_logger
from quip_to_docmost.manifest import (
    MANIFEST_NAME,
    STATUS_ERROR,
    STATUS_LOADED,
    Manifest,
    PageNode,
    SpaceNode,
    count_pages,
    walk_pages,
)
from quip_to_docmost.util import unique_slug

log = get_logger(__name__)

_ASSETS_PAGE_TITLE = "Quip Imported Assets"


class Loader:
    def __init__(self, client: DocmostClient | None, settings: Settings) -> None:
        self._client = client
        self._settings = settings
        self._export_dir = settings.export_dir
        self._manifest_path = self._export_dir / MANIFEST_NAME
        self._manifest: Manifest | None = None
        self._existing_slugs: set[str] = set()
        self._progress: Progress | None = None
        self._task_id: TaskID | None = None
        self.stats = {"spaces": 0, "pages": 0, "images": 0, "skipped": 0, "errors": 0}

    # -- public --------------------------------------------------------------

    def run(self, manifest: Manifest, *, dry_run: bool = False) -> dict[str, int]:
        if dry_run:
            return self._dry_run(manifest)

        client = self._require_client()
        self._manifest = manifest
        client.login()
        log.info("Logged in to Docmost at %s", self._settings.docmost_base_url)

        self._existing_slugs = {
            s["slug"] for s in client.list_spaces() if isinstance(s, dict) and s.get("slug")
        }

        total = sum(count_pages(s.pages, include_folders=True) for s in manifest.spaces)
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
        ) as progress:
            self._progress = progress
            self._task_id = progress.add_task("Loading pages", total=total)
            for space in manifest.spaces:
                self._load_space(space)

        self._save()
        log.info(
            "Load complete: %d space(s), %d page(s) created, %d image(s), %d skipped, %d error(s).",
            self.stats["spaces"],
            self.stats["pages"],
            self.stats["images"],
            self.stats["skipped"],
            self.stats["errors"],
        )
        return self.stats

    # -- spaces --------------------------------------------------------------

    def _require_client(self) -> DocmostClient:
        if self._client is None:
            raise RuntimeError("A Docmost client is required unless dry_run=True.")
        return self._client

    def _load_space(self, space: SpaceNode) -> None:
        client = self._require_client()
        if not space.docmost_space_id:
            try:
                slug = unique_slug(space.slug, self._existing_slugs)
                space.slug = slug
                created = client.create_space(space.name, slug)
                space.docmost_space_id = created.get("id")
                self.stats["spaces"] += 1
                log.info("Created space '%s' (slug=%s)", space.name, slug)
                self._save()
            except DocmostError as exc:
                self.stats["errors"] += 1
                log.error("Could not create space '%s': %s — skipping it.", space.name, exc)
                self._advance(count_pages(space.pages, include_folders=True))
                return

        space_id = space.docmost_space_id
        if space_id is None:
            log.error("Space '%s' has no Docmost id; skipping.", space.name)
            self._advance(count_pages(space.pages, include_folders=True))
            return

        if self._space_needs_assets(space) and not space.docmost_assets_page_id:
            assets_page = client.create_page(space_id=space_id, title=_ASSETS_PAGE_TITLE)
            space.docmost_assets_page_id = assets_page.get("id")
            self._save()

        self._load_pages(space, space.pages, parent_id=None)

    @staticmethod
    def _space_needs_assets(space: SpaceNode) -> bool:
        return any(page.assets for page in walk_pages(space.pages))

    # -- pages ---------------------------------------------------------------

    def _load_pages(self, space: SpaceNode, pages: list[PageNode], parent_id: str | None) -> None:
        for node in pages:
            page_id = node.docmost_page_id
            if page_id:
                self.stats["skipped"] += 1
            elif not node.is_folder and not node.html_file:
                # Document not extracted yet (partial run / extraction error);
                # leave it for a later run rather than creating an empty page.
                self.stats["skipped"] += 1
                self._advance(1)
                continue
            else:
                page_id = self._create_page(space, node, parent_id)
            self._advance(1)

            if page_id is None:
                child_count = count_pages(node.children, include_folders=True)
                if child_count:
                    log.warning(
                        "Skipping %d descendant page(s) of failed page '%s'.",
                        child_count,
                        node.title,
                    )
                    self._advance(child_count)
                continue

            if node.children:
                self._load_pages(space, node.children, page_id)

    def _create_page(self, space: SpaceNode, node: PageNode, parent_id: str | None) -> str | None:
        assert space.docmost_space_id is not None
        client = self._require_client()
        try:
            if node.is_folder:
                created = client.create_page(
                    space_id=space.docmost_space_id, title=node.title, parent_page_id=parent_id
                )
            else:
                html = self._render_content(space, node)
                created = client.create_page(
                    space_id=space.docmost_space_id,
                    title=node.title,
                    parent_page_id=parent_id,
                    content=html or None,
                    content_format="html",
                )
            node.docmost_page_id = created.get("id")
            node.status = STATUS_LOADED
            node.error = None
            self.stats["pages"] += 1
            self._save()
            return node.docmost_page_id
        except (DocmostError, OSError) as exc:
            node.status = STATUS_ERROR
            node.error = str(exc)
            self.stats["errors"] += 1
            log.warning("Failed to create page '%s': %s", node.title, exc)
            self._save()
            return None

    def _render_content(self, space: SpaceNode, node: PageNode) -> str:
        if not node.html_file:
            return ""
        path = self._export_dir / node.html_file
        if not path.exists():
            raise OSError(f"HTML artifact missing: {node.html_file}")
        html = path.read_text(encoding="utf-8")
        if not node.assets:
            return html
        return self._embed_images(space, node, html)

    def _embed_images(self, space: SpaceNode, node: PageNode, html: str) -> str:
        assets_page_id = space.docmost_assets_page_id
        if not assets_page_id:
            log.warning(
                "No assets page for space '%s'; dropping images in '%s'.", space.name, node.title
            )
            return self._strip_marked_images(html)

        client = self._require_client()
        resolved: dict[str, tuple[str, str]] = {}
        for asset in node.assets:
            if asset.docmost_attachment_id:  # already uploaded on a previous run
                file_name = asset.docmost_file_name or asset.filename
                url = f"/api/files/{asset.docmost_attachment_id}/{file_name}"
                resolved[asset.key] = (url, asset.docmost_attachment_id)
                resolved.setdefault(asset.blob_id, (url, asset.docmost_attachment_id))
                continue
            file_path = self._export_dir / asset.file
            if not file_path.exists():
                log.warning("Asset file missing on disk: %s", asset.file)
                continue
            attachment = client.upload_file(
                page_id=assets_page_id,
                filename=asset.filename,
                data=file_path.read_bytes(),
                content_type=asset.content_type,
            )
            attachment_id = attachment.get("id")
            if not attachment_id:
                continue
            file_name = attachment.get("fileName") or asset.filename
            asset.docmost_attachment_id = attachment_id
            asset.docmost_file_name = file_name
            self._save()  # persist before page create so a later failure won't re-upload
            resolved[asset.key] = (f"/api/files/{attachment_id}/{file_name}", attachment_id)
            resolved.setdefault(
                asset.blob_id, (f"/api/files/{attachment_id}/{file_name}", attachment_id)
            )
            self.stats["images"] += 1

        soup = BeautifulSoup(html, "html.parser")
        for img in soup.find_all("img"):
            blob = img.get(MARKER_ATTR)
            if not blob:
                continue
            mapping = resolved.get(blob)
            if mapping is None:
                img.decompose()
                continue
            src, attachment_id = mapping
            alt = img.get("alt")
            img.attrs = {"src": src, "data-attachment-id": attachment_id}
            if alt:
                img["alt"] = alt
        return str(soup)

    @staticmethod
    def _strip_marked_images(html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")
        for img in soup.find_all("img"):
            if img.get(MARKER_ATTR):
                img.decompose()
        return str(soup)

    # -- helpers -------------------------------------------------------------

    def _advance(self, amount: int) -> None:
        if self._progress is not None and self._task_id is not None and amount:
            self._progress.advance(self._task_id, amount)

    def _save(self) -> None:
        if self._manifest is not None:
            self._manifest.save(self._manifest_path)

    def _dry_run(self, manifest: Manifest) -> dict[str, int]:
        stats = {"spaces": len(manifest.spaces), "pages": 0, "images": 0, "folders": 0}
        for space in manifest.spaces:
            docs = count_pages(space.pages, include_folders=False)
            folders = count_pages(space.pages, include_folders=True) - docs
            images = sum(len(p.assets) for p in walk_pages(space.pages))
            stats["pages"] += docs
            stats["folders"] += folders
            stats["images"] += images
            log.info(
                "[dry-run] space '%s' (slug=%s): %d document(s), %d folder(s), %d image(s)",
                space.name,
                space.slug,
                docs,
                folders,
                images,
            )
        log.info(
            "[dry-run] total: %d space(s), %d document(s), %d folder(s), %d image(s). "
            "No changes were made.",
            stats["spaces"],
            stats["pages"],
            stats["folders"],
            stats["images"],
        )
        return stats
