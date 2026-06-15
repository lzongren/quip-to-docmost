# Security Policy

`quip-to-docmost` works with Quip API tokens, Docmost admin credentials, exported
documents, and uploaded attachments. Treat migration bundles as private data.

## Supported versions

Security fixes are handled on the current `main` branch until formal releases are
cut. Once tagged releases exist, fixes will target the latest minor release when
practical.

## Reporting a vulnerability

Please report security issues privately through GitHub Security Advisories for this
repository.

If advisories are not available yet, open a minimal issue asking for a private
contact path. Do not include exploit details, real tokens, `.env` contents,
`manifest.json`, exported documents, or private URLs in a public issue.

## Handling sensitive local files

The repository ignores `.env`, `.env.*`, and `export/` by default. Before publishing
or sharing a branch, run:

```bash
git status --short
git check-ignore -v .env export
```
