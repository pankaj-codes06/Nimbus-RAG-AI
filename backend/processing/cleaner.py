"""Text cleaning, normalization, and repeated header/footer removal."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter

_PAGE_NUM_RE = re.compile(r"^\s*(?:page\s+\d+(?:\s+of\s+\d+)?|\d+\s*/\s*\d+)\s*$", re.IGNORECASE)
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """Unicode-normalize, fix line endings, and collapse redundant whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")  # non-breaking space
    text = text.replace("\u200b", "")  # zero-width space

    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        line = _MULTI_SPACE_RE.sub(" ", line).strip()
        if _PAGE_NUM_RE.match(line):
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines)
    result = _MULTI_NEWLINE_RE.sub("\n\n", result).strip()
    return result


def strip_repeated_headers_footers(pages_text: list[str]) -> list[str]:
    """Remove boilerplate running header/footer lines repeated across >= 60% of pages."""
    if len(pages_text) < 3:
        return pages_text

    line_page_counts: Counter[str] = Counter()
    for ptxt in pages_text:
        lines = [l.strip() for l in ptxt.splitlines() if l.strip()]
        # Only inspect top 2 and bottom 2 lines of each page
        edge_lines = set(lines[:2] + lines[-2:])
        for line in edge_lines:
            if len(line) <= 100:
                line_page_counts[line] += 1

    threshold = max(2, int(len(pages_text) * 0.6))
    repeated = {line for line, count in line_page_counts.items() if count >= threshold}
    if not repeated:
        return pages_text

    cleaned_pages: list[str] = []
    for ptxt in pages_text:
        lines = ptxt.splitlines()
        out: list[str] = []
        for idx, line in enumerate(lines):
            stripped = line.strip()
            is_edge = idx < 2 or idx >= len(lines) - 2
            if is_edge and stripped in repeated:
                continue
            out.append(line)
        cleaned_pages.append("\n".join(out).strip())
    return cleaned_pages


def compute_content_hash(text: str) -> str:
    """Compute SHA-256 of canonicalized text for exact duplicate detection."""
    canonical = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
