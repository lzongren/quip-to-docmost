"""Clean Quip document HTML and mark embedded images for later resolution.

Quip embeds images as ``<img src="/blob/{threadId}/{blobId}">``. We cannot keep
those URLs (they require Quip auth), so during extraction each blob is downloaded
locally and the ``<img>`` is rewritten to a neutral marker:

    <img data-q2d-asset="{blobId}">

The loader later replaces each marker with a real Docmost attachment URL.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from bs4 import BeautifulSoup

MARKER_ATTR = "data-q2d-asset"

_BLOB_RE = re.compile(r"/?blob/(?P<thread>[A-Za-z0-9_-]+)/(?P<blob>[A-Za-z0-9_-]+)")
_STRIP_ATTRS = frozenset({"id", "class"})
_DROP_PREFIXES = ("data-",)


def _parse(html: str) -> BeautifulSoup:
    # "html.parser" keeps the input as a fragment (no <html>/<body> wrapper).
    return BeautifulSoup(html or "", "html.parser")


def asset_key(thread_id: str, blob_id: str) -> str:
    """Stable marker for a Quip blob reference."""
    return f"{thread_id}/{blob_id}"


def _blob_ref_from_src(src: str) -> tuple[str, str] | None:
    match = _BLOB_RE.search(src or "")
    if not match:
        return None
    return match.group("thread"), match.group("blob")


def find_blob_refs(html: str) -> list[tuple[str, str]]:
    """Return de-duplicated ``(thread_id, blob_id)`` pairs for every embedded blob image."""
    soup = _parse(html)
    refs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for img in soup.find_all("img"):
        ref = _blob_ref_from_src(img.get("src") or "")
        if ref is None:
            continue
        if ref not in seen:
            seen.add(ref)
            refs.append(ref)
    return refs


def clean_and_mark(html: str) -> str:
    """Strip Quip-specific cruft and replace blob ``<img>`` srcs with markers."""
    soup = _parse(html)

    for junk in soup.find_all(["script", "style"]):
        junk.decompose()

    for img in soup.find_all("img"):
        ref = _blob_ref_from_src(img.get("src") or "")
        if ref:
            alt = img.get("alt")
            img.attrs = {}
            img[MARKER_ATTR] = asset_key(*ref)
            if alt:
                img["alt"] = alt

    for tag in soup.find_all(True):
        if tag.name == "img":
            continue
        for attr in list(tag.attrs):
            if attr == MARKER_ATTR:
                continue
            if attr in _STRIP_ATTRS or any(attr.startswith(p) for p in _DROP_PREFIXES):
                del tag[attr]

    return str(soup)


def replace_asset_markers(html: str, resolver: Callable[[str], str | None]) -> str:
    """Replace each marked ``<img>`` with a concrete ``src`` returned by ``resolver``.

    ``resolver(blob_id)`` returns the new src, or ``None`` to drop the image.
    """
    soup = _parse(html)
    for img in soup.find_all("img"):
        blob = img.get(MARKER_ATTR)
        if not blob:
            continue
        new_src = resolver(blob)
        if new_src is None:
            img.decompose()
            continue
        alt = img.get("alt")
        img.attrs = {"src": new_src}
        if alt:
            img["alt"] = alt
    return str(soup)
