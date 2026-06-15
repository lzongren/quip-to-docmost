# Contributing

Thanks for helping make `quip-to-docmost` better.

This project handles private workspace content and credentials, so the main rule is:
do not paste real Quip exports, `.env` values, Docmost cookies, tokens, or private
workspace URLs into issues, pull requests, or test fixtures.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

## Before opening a pull request

Run the same checks as CI:

```bash
ruff check .
ruff format --check .
mypy src
pytest
```

If you change migration behavior, add or update tests that use mocked Quip or Docmost
responses. Avoid tests that require live services.

## Useful contribution areas

- Better handling for unusual Quip HTML.
- More Docmost API compatibility notes as new Docmost versions ship.
- Safer resume/idempotency behavior.
- Clearer docs for enterprise Quip tenants.

## Pull request guidelines

- Keep changes focused and explain the user-visible migration impact.
- Include before/after examples for converter changes when practical.
- Update `README.md` or `.env.example` when configuration or CLI behavior changes.
- Do not commit generated `export/` bundles, local virtualenvs, caches, or secrets.
