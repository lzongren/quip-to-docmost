"""Small, dependency-free string/path helpers shared across the package."""

from __future__ import annotations

import mimetypes
import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_FILENAME_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CONTENT_TYPE_EXT_OVERRIDES = {
    "image/jpeg": ".jpg",
    "image/svg+xml": ".svg",
    "image/x-icon": ".ico",
}


def slugify_alnum(text: str, *, fallback: str = "space", max_length: int = 100) -> str:
    """Produce an alphanumeric-only slug.

    Docmost space slugs are validated with ``@IsAlphanumeric()`` (a-z, A-Z, 0-9 only)
    and must be 2-100 characters, so we strip everything else rather than hyphenate.
    """
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = _NON_ALNUM.sub("", ascii_text)
    if len(slug) < 2:
        slug = (slug + fallback)[:max_length]
    return slug[:max_length] or fallback


def safe_filename(text: str, *, fallback: str = "untitled", max_length: int = 120) -> str:
    """Sanitise a string for use as a file or directory name on disk."""
    name = (text or "").strip().replace("/", "-")
    name = _FILENAME_BAD.sub("_", name)
    name = name.strip(". ")
    if not name:
        name = fallback
    return name[:max_length]


def ext_from_content_type(content_type: str | None, *, default: str = ".bin") -> str:
    """Best-effort file extension (including the dot) for a MIME type."""
    if not content_type:
        return default
    base = content_type.split(";")[0].strip().lower()
    if base in _CONTENT_TYPE_EXT_OVERRIDES:
        return _CONTENT_TYPE_EXT_OVERRIDES[base]
    return mimetypes.guess_extension(base) or default


def unique_name(candidate: str, taken: set[str]) -> str:
    """Return ``candidate`` (or ``candidate-2``, ``candidate-3`` ...) not present in ``taken``.

    The chosen name is added to ``taken`` as a side effect.
    """
    name = candidate
    counter = 2
    while name in taken:
        name = f"{candidate}-{counter}"
        counter += 1
    taken.add(name)
    return name


def unique_slug(candidate: str, taken: set[str]) -> str:
    """Like :func:`unique_name` but appends digits without a separator.

    Docmost space slugs must be alphanumeric, so disambiguation uses ``slug2`` rather
    than ``slug-2``. The chosen slug is added to ``taken`` as a side effect.
    """
    slug = candidate
    counter = 2
    while slug in taken:
        slug = f"{candidate}{counter}"
        counter += 1
    taken.add(slug)
    return slug


def clamp_space_name(name: str, *, fallback: str = "Quip Space") -> str:
    """Clamp a folder title to Docmost's space-name limits (2-100 characters)."""
    cleaned = (name or "").strip() or fallback
    if len(cleaned) < 2:
        cleaned = f"{cleaned} {fallback}".strip()
    return cleaned[:100]
