"""Command-line interface for quip-to-docmost."""

from pathlib import Path

import httpx
import typer
from rich.tree import Tree

from quip_to_docmost import __version__
from quip_to_docmost.config import ConfigError, Settings, load_settings
from quip_to_docmost.docmost.client import DocmostClient, DocmostError
from quip_to_docmost.log import console, get_logger, setup_logging
from quip_to_docmost.manifest import MANIFEST_NAME, Manifest
from quip_to_docmost.pipeline.extract import Extractor
from quip_to_docmost.pipeline.load import Loader
from quip_to_docmost.quip.client import QuipClient
from quip_to_docmost.quip.crawler import FolderNode, QuipCrawler, SpacePlan, count_threads

log = get_logger(__name__)

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Migrate your Quip documents and folders into a self-hosted Docmost instance.",
)


def _fail(message: str) -> None:
    console.print(f"[red]Error:[/] {message}")
    raise typer.Exit(code=1)


def _quip_client(settings: Settings) -> QuipClient:
    return QuipClient(
        token=settings.quip_token,
        base_url=settings.quip_api_base,
        requests_per_minute=settings.quip_requests_per_minute,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
    )


def _docmost_client(settings: Settings) -> DocmostClient:
    return DocmostClient(
        base_url=settings.docmost_api_base,
        email=settings.docmost_email,
        password=settings.docmost_password,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
    )


def _render_plans(plans: list[SpacePlan]) -> None:
    tree = Tree("[bold]Quip[/] (will become Docmost spaces)")

    def add_folder(branch: Tree, folder: FolderNode) -> None:
        if folder.thread_ids:
            branch.add(f"[dim]{len(folder.thread_ids)} document(s) here[/]")
        for sub in folder.subfolders:
            child = branch.add(f"[blue]{sub.title}/[/] [dim]({count_threads(sub)})[/]")
            add_folder(child, sub)

    for plan in plans:
        space_branch = tree.add(
            f"[bold green]{plan.name}[/] [dim]({count_threads(plan.root)} docs)[/]"
        )
        add_folder(space_branch, plan.root)

    console.print(tree)


@app.command()
def version() -> None:
    """Print the version and exit."""
    console.print(f"quip-to-docmost {__version__}")


@app.command()
def doctor() -> None:
    """Check configuration and connectivity to both Quip and Docmost."""
    settings = load_settings()
    setup_logging(settings.log_level)

    console.print("[bold]Quip[/]")
    if not settings.quip_token:
        console.print("  [yellow]QUIP_TOKEN not set[/] — see .env.example")
    else:
        try:
            with _quip_client(settings) as client:
                user = client.get_authenticated_user()
            console.print(f"  [green]OK[/] authenticated as {user.name or user.id}")
        except Exception as exc:
            console.print(f"  [red]FAILED[/] {exc}")

    console.print("[bold]Docmost[/]")
    try:
        settings.require_docmost()
    except ConfigError as exc:
        console.print(f"  [yellow]{exc}[/]")
        return
    try:
        with _docmost_client(settings) as client:
            client.login()
            spaces = client.list_spaces()
        console.print(f"  [green]OK[/] logged in; {len(spaces)} existing space(s)")
    except Exception as exc:
        console.print(f"  [red]FAILED[/] {exc}")


@app.command()
def tree() -> None:
    """Crawl Quip and print the folder structure that will be migrated (read-only)."""
    settings = load_settings()
    setup_logging(settings.log_level)
    try:
        settings.require_quip()
        with _quip_client(settings) as client:
            plans = QuipCrawler(client).crawl()
    except ConfigError as exc:
        _fail(str(exc))
    except Exception as exc:
        _fail(f"Quip crawl failed: {exc}")
    else:
        if not plans:
            console.print("[yellow]No folders found.[/]")
        else:
            _render_plans(plans)


@app.command()
def extract(
    export_dir: Path | None = typer.Option(None, help="Override the export directory."),
    resume: bool = typer.Option(True, "--resume/--no-resume", help="Skip already-extracted docs."),
    limit: int | None = typer.Option(None, help="Only extract this many new documents."),
    originals: bool = typer.Option(
        False, "--originals/--no-originals", help="Also download original docx/xlsx/pdf files."
    ),
) -> None:
    """Download Quip content into a local export bundle."""
    settings = load_settings()
    if export_dir is not None:
        settings.export_dir = export_dir
    setup_logging(settings.log_level)
    try:
        settings.require_quip()
        with _quip_client(settings) as client:
            Extractor(client, settings).run(resume=resume, limit=limit, originals=originals)
    except ConfigError as exc:
        _fail(str(exc))
    except Exception as exc:
        _fail(f"Extraction failed: {exc}")


@app.command()
def load(
    export_dir: Path | None = typer.Option(None, help="Override the export directory."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Report what would happen; make no changes."
    ),
) -> None:
    """Push a previously extracted bundle into Docmost."""
    settings = load_settings()
    if export_dir is not None:
        settings.export_dir = export_dir
    setup_logging(settings.log_level)

    manifest_path = settings.export_dir / MANIFEST_NAME
    if not manifest_path.exists():
        _fail(f"No manifest at {manifest_path}. Run `extract` first.")
    manifest = Manifest.load(manifest_path)

    try:
        if dry_run:
            Loader(None, settings).run(manifest, dry_run=True)
            return
        settings.require_docmost()
        with _docmost_client(settings) as client:
            Loader(client, settings).run(manifest)
    except ConfigError as exc:
        _fail(str(exc))
    except (DocmostError, httpx.HTTPError) as exc:
        _fail(f"Docmost request failed: {exc}")


@app.command()
def migrate(
    export_dir: Path | None = typer.Option(None, help="Override the export directory."),
    resume: bool = typer.Option(True, "--resume/--no-resume", help="Skip already-done work."),
    limit: int | None = typer.Option(None, help="Only extract this many new documents."),
    originals: bool = typer.Option(
        False, "--originals/--no-originals", help="Also download original docx/xlsx/pdf files."
    ),
) -> None:
    """Run extract then load in one go."""
    settings = load_settings()
    if export_dir is not None:
        settings.export_dir = export_dir
    setup_logging(settings.log_level)

    try:
        settings.require_quip()
        settings.require_docmost()
        with _quip_client(settings) as quip:
            manifest = Extractor(quip, settings).run(
                resume=resume, limit=limit, originals=originals
            )
        with _docmost_client(settings) as docmost:
            Loader(docmost, settings).run(manifest)
    except ConfigError as exc:
        _fail(str(exc))
    except (DocmostError, httpx.HTTPError) as exc:
        _fail(f"Request failed: {exc}")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
