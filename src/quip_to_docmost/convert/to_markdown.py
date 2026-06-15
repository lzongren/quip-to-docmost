"""Render cleaned HTML to Markdown for a human-readable copy of the export.

Docmost is loaded from the HTML artifact (higher fidelity); the Markdown copy
exists purely so the export bundle is pleasant to read and portable.
"""

from __future__ import annotations

import re

from markdownify import markdownify

_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")


def html_to_markdown(html: str) -> str:
    text = markdownify(html or "", heading_style="ATX", bullets="-")
    text = _EXCESS_BLANK_LINES.sub("\n\n", text).strip()
    return text + "\n" if text else ""
