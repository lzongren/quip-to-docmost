# Public Release Checklist

Use this checklist before making the repository public or pushing a release tag.

## Local safety check

```bash
git status --short
git check-ignore -v .env export .claude .venv
ruff check .
ruff format --check .
mypy src
pytest
```

Confirm that no private migration data is staged:

```bash
git diff --cached --name-only
```

The staged list should include source, tests, docs, and project metadata only. It
should not include `.env`, `export/`, caches, virtualenvs, or generated Quip content.

## Create the GitHub repository

With the GitHub CLI:

```bash
gh repo create lzongren/quip-to-docmost --public --source=. --remote=origin
git push -u origin main
```

Or create an empty public repository in the GitHub UI, then:

```bash
git remote add origin git@github.com:lzongren/quip-to-docmost.git
git push -u origin main
```

## Recommended GitHub settings

- Enable private vulnerability reporting.
- Enable Dependabot alerts.
- Protect `main` once the first public push is green.
- Require the `CI` workflow before merging pull requests.
- Add repository topics: `quip`, `docmost`, `migration`, `knowledge-base`, `python`.

## First release

After the public push and a green CI run:

```bash
git tag v0.1.0
git push origin v0.1.0
```

Create a GitHub Release from the tag and use `CHANGELOG.md` as the source notes.
