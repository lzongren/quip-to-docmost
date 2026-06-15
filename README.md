# quip-to-docmost

[![CI](https://github.com/lzongren/quip-to-docmost/actions/workflows/ci.yml/badge.svg)](https://github.com/lzongren/quip-to-docmost/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](./LICENSE)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

Migrate your [Quip](https://quip.com) documents and folders into a self-hosted
[Docmost](https://docmost.com) instance.

It crawls your Quip account, downloads every document (with its images) into a
portable local **export bundle**, then recreates the folder tree as Docmost
**spaces** and nested **pages** — content and images included.

The migration is split into two phases so it is debuggable, resumable, and safe to
re-run:

```
Quip  ──extract──▶  ./export (HTML + images + manifest.json)  ──load──▶  Docmost
```

---

## Project status

This is a v0.x migration utility that has been tested on real Quip exports and
Docmost v0.90.x. It is designed to be conservative and resumable, but you should
still run a small `--limit` migration first and keep a Docmost backup before a
full import.

## Features

- **Faithful structure** — each top-level Quip folder becomes a Docmost space; nested
  folders become nested pages.
- **Images preserved** — embedded Quip image blobs are downloaded and re-uploaded as
  Docmost attachments.
- **High fidelity** — pages are sent as HTML and converted by Docmost's own editor
  pipeline (headings, lists, tables, task lists, code blocks, ...).
- **Resumable & idempotent** — progress is written to `manifest.json` after every step;
  re-running skips work that is already done, so rate limits or a dropped connection are
  never fatal.
- **Portable bundle** — the `export/` directory is plain HTML + Markdown + images you own,
  independent of Docmost.
- **Rate-limit friendly** — Quip requests are throttled and automatically retried with
  backoff.

## Requirements

- Python 3.11+
- A Quip **personal API token** — generate one at <https://quip.com/dev/token>
  (for an enterprise tenant, use the equivalent `/dev/token` page on your host).
- A Docmost account that is a **workspace admin/owner** (required to create spaces).

> Verified against **Docmost v0.90.x**. Importing DOCX/PDF requires a Docmost
> enterprise license; this tool deliberately uses Markdown/HTML, which work on the
> free self-hosted edition.

## Safety and privacy

- `.env` and `.env.*` are git-ignored; do not commit real Quip or Docmost credentials.
- `export/` is git-ignored because it contains your Quip document content, images, and
  manifest metadata.
- Sanitize logs, tracebacks, and sample HTML before sharing them in public issues.
- Prefer `q2d migrate --limit 5` and `q2d load --dry-run` before a full migration.

## Installation

```bash
git clone https://github.com/lzongren/quip-to-docmost.git
cd quip-to-docmost

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
```

This installs two equivalent console commands: `quip-to-docmost` and the shorter `q2d`.

## Configuration

Copy the example environment file and fill it in:

```bash
cp .env.example .env
```

```dotenv
QUIP_TOKEN=your-quip-token
QUIP_BASE_URL=https://platform.quip.com/1     # see note below for enterprise tenants

DOCMOST_BASE_URL=https://docmost.example.com  # your instance origin, no /api, no trailing slash
DOCMOST_EMAIL=admin@example.com
DOCMOST_PASSWORD=your-password
```

> **Enterprise Quip note:** tenants such as `your-company.quip.com` may use a
> different API host than the default `platform.quip.com`. If `q2d doctor` fails to
> authenticate to Quip, check the host referenced by your tenant's `/dev/token` page
> and set `QUIP_BASE_URL` accordingly (keep the trailing `/1`).

`.env` is git-ignored. All settings can also be passed as environment variables.

## Usage

Run a connectivity check first:

```bash
q2d doctor
```

Preview the folder structure that will be migrated (read-only):

```bash
q2d tree
```

Then either run the two phases separately…

```bash
q2d extract              # Quip -> ./export
q2d load --dry-run       # preview what would be created in Docmost
q2d load                 # ./export -> Docmost
```

…or do both at once:

```bash
q2d migrate
```

### Handy options

| Command | Option | Purpose |
| --- | --- | --- |
| `extract`, `migrate` | `--limit N` | Only extract `N` new documents (great for a trial run). |
| `extract`, `migrate` | `--no-resume` | Re-extract everything instead of skipping done docs. |
| `extract`, `migrate` | `--originals` | Also download original `.docx`/`.xlsx`/`.pdf` into `export/exports/`. |
| `extract`, `load`, `migrate` | `--export-dir PATH` | Use a different bundle location. |
| `load` | `--dry-run` | Report spaces/pages/images that would be created; change nothing. |

A typical first run:

```bash
q2d doctor
q2d migrate --limit 5     # sanity-check a handful of docs end-to-end
q2d migrate               # then the full migration (resumes from where the trial left off)
```

## How it works

### Extract

1. `GET /users/current` discovers your root folders (private, desktop, shared, group).
2. Folders are crawled recursively; documents are de-duplicated so a doc shared into
   multiple folders is migrated once.
3. Each thread's HTML is cleaned, its image blobs downloaded, and the result written to
   `export/content/<space>/…` as `.html` (used for loading) plus a readable `.md` copy.
4. Everything — the tree, file paths, and per-page status — is recorded in
   `export/manifest.json`.

### Load

1. Logs in to Docmost (cookie auth) and lists existing spaces.
2. Creates one space per top-level Quip folder (alphanumeric slug, de-duplicated).
3. Walks the page tree depth-first, creating each page via `POST /pages/create` with
   `format=html` so Docmost builds the ProseMirror document **and** the collaborative
   (Yjs) state in one call.
4. For images: because Docmost assigns attachment IDs on upload and uploads require an
   existing page, each space gets one **"Quip Imported Assets"** page that owns the
   uploaded images; documents then reference those attachment URLs directly when created.
5. Docmost page IDs are written back into the manifest so the load is resumable.

## Limitations

- **Comments, version history, and sharing/permissions are not migrated** — only document
  content and structure.
- **Slides**: Quip's slide HTML is sparse, so slide decks import as near-empty pages. Use
  `--originals` to keep a `.pdf` copy of each deck in the bundle.
- **Spreadsheets** import as HTML tables (formulas are not preserved). Use `--originals`
  to keep the `.xlsx`.
- Each space gets a `Quip Imported Assets` page that holds imported images — leave it in
  place (deleting it would break those images).

## Development

```bash
pip install -e ".[dev]"
pre-commit install     # optional: run lint/format/type-check on commit

ruff check .           # lint
ruff format .          # format
mypy src               # type-check
pytest                 # tests
```

See [CONTRIBUTING.md](./CONTRIBUTING.md) for the contribution workflow and
[docs/public-release-checklist.md](./docs/public-release-checklist.md) for the
public release checklist.

## Security

Please report vulnerabilities privately through GitHub Security Advisories. See
[SECURITY.md](./SECURITY.md) for details.

## Changelog

Release notes live in [CHANGELOG.md](./CHANGELOG.md).

## License

[MIT](./LICENSE)
