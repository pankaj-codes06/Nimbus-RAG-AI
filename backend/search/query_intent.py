"""Lightweight query-intent detection for comparison, summarization, and cross-document RAG."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.app.models import DocumentChunk

# Generic instruction/meta words that should not penalize term coverage or BM25 relevance gating.
INTENT_FILLER_WORDS = {
    "compare", "comparison", "comparing", "contrast", "difference", "differences",
    "between", "versus", "vs", "diff", "differ", "changed", "change", "changes",
    "summarize", "summary", "summarise", "overview", "tldr", "recap", "brief",
    "outline", "highlights", "key", "points", "explain", "describe", "give", "me",
    "tell", "show", "list", "both", "all", "current", "latest", "active", "new",
    "old", "previous", "prior", "past", "earlier", "archived", "archive", "version",
    "versions", "with", "from", "document", "documents", "file", "files", "and",
}

_COMPARE_RE = re.compile(
    r"\b(?:compare|comparison|comparing|contrast|difference(?:s)?|versus|vs\.?|how\s+did\s+.+\s+change|diff)\b",
    re.IGNORECASE,
)
_SUMMARY_RE = re.compile(
    r"\b(?:summarize|summarise|summary|overview|tl;?dr|recap|key\s+points|outline|brief\s+of|highlights\s+of)\b",
    re.IGNORECASE,
)
_HISTORICAL_RE = re.compile(
    r"\b(?:archived?|old|previous|prior|earlier|former|historical|past\s+version|202[0-5])\b",
    re.IGNORECASE,
)
_FILENAME_RE = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9._() -]*\.(?:pdf|docx|txt|md))\b", re.IGNORECASE)
_CROSS_DOC_CUE_RE = re.compile(r"\s+\band\b\s+", re.IGNORECASE)

# Meta/setup/example files that must NEVER be treated as authoritative policy docs
# unless the user explicitly asks about setup/README/sample questions or names the file.
_META_FILENAMES = {
    "readme.txt",
    "readme.md",
    "instructions.txt",
    "instructions.md",
    "sample_queries.md",
    "sample_questions.txt",
}
_META_SECTIONS = {
    "sample questions",
    "example questions",
    "example queries",
    "test questions",
    "sample queries",
    "setup",
    "setup instructions",
}
_META_QUERY_RE = re.compile(
    r"\b(?:readme|sample\s+questions?|example\s+quer(?:y|ies)|test\s+questions?|"
    r"instructions\.txt|sync_changes|manage\s+versions|upload\s+the\s+contents|"
    r"save\s+as\s+google\s+docs|setup\s+instructions?|google\s+drive\s+setup|"
    r"nimbus_rag_test)\b",
    re.IGNORECASE,
)

# Security / IT incident topics and high-specificity event keywords.
_SECURITY_TOPIC_RE = re.compile(
    r"\b(?:laptops?|lost|stolen|theft|passwords?|mfa|multi[- ]factor|"
    r"security\s+incidents?|data\s+breach(?:es)?|breach(?:es)?|"
    r"phish(?:ing)?|ransomware|malware|compromis(?:e|ed)|"
    r"devices?|wipe|lock(?:ed)?\s+account|account\s+lock|ciso|sop[- ]sec)\b",
    re.IGNORECASE,
)
_SECURITY_SPECIFIC_EVENT_RE = re.compile(
    r"\b(?:phish(?:ing)?|breach(?:es)?|ransomware|malware|compromis(?:e|ed))\b",
    re.IGNORECASE,
)
_SECURITY_DOC_NAME_RE = re.compile(
    r"(?:security|sop[-_ ]?sec|infosec|cyber|incident|it[-_ ]?sop)",
    re.IGNORECASE,
)
_SECURITY_CONTENT_RE = re.compile(
    r"\b(?:sop[- ]sec|it\s+helpdesk|ciso|mfa|passwords?|wipes?\s+the\s+device|"
    r"locks?\s+the\s+account|security\s+incident|stolen\s+laptop|lost\s+or\s+stolen|"
    r"phish(?:ing)?|data\s+breach|ransomware|malware)\b",
    re.IGNORECASE,
)


def is_query_about_meta_setup(query: str) -> bool:
    """Return True if the user is explicitly asking about README/setup/sample-question docs."""
    return bool(_META_QUERY_RE.search(query or ""))


def is_meta_or_example_chunk(chunk: "DocumentChunk") -> bool:
    """Return True for setup guides, README files, and example-question lists."""
    fname = (chunk.file_name or "").strip().lower()
    folder = (chunk.folder_path or "").strip().lower()
    section = (chunk.section or "").strip().lower()

    if fname in _META_FILENAMES:
        return True
    if "sync_changes" in folder and fname.startswith("instruction"):
        return True
    if section in _META_SECTIONS:
        return True

    # Detect chunks that are predominantly bulleted example questions ("- What ...?", "- How ...?")
    lines = [
        ln.strip()
        for ln in (chunk.sanitized_text or "").splitlines()
        if ln.strip() and not ln.strip().startswith("[Document:")
    ]
    if len(lines) >= 3:
        q_bullets = sum(
            1 for ln in lines if re.match(r"^[-*•]\s+.+\?$", ln)
        )
        if q_bullets / len(lines) >= 0.6:
            return True
    return False


def detect_domain_topic(query: str) -> str | None:
    """Detect specialized policy domains ('security') for domain-aware relevance ranking."""
    if _SECURITY_TOPIC_RE.search(query or ""):
        return "security"
    return None


def security_event_terms(query: str) -> list[str]:
    """Return high-specificity security event terms (phishing, breach, compromised, etc.)."""
    return [m.lower() for m in _SECURITY_SPECIFIC_EVENT_RE.findall(query or "")]


def is_security_document(chunk: "DocumentChunk") -> bool:
    """Check title, folder, section, and content together to identify IT/security SOPs."""
    fname = chunk.file_name or ""
    folder = chunk.folder_path or ""
    section = chunk.section or ""
    text = chunk.sanitized_text or ""

    if _SECURITY_DOC_NAME_RE.search(fname) or _SECURITY_DOC_NAME_RE.search(section):
        return True
    if "/sops" in f"/{folder.lower()}" and _SECURITY_CONTENT_RE.search(text):
        return True
    if len(_SECURITY_CONTENT_RE.findall(text)) >= 2:
        return True
    return False


@dataclass
class QueryIntent:
    intent: str = "factual"  # "comparison" | "summarization" | "cross_document" | "factual"
    include_archived: bool = False
    explicit_files: list[str] = field(default_factory=list)
    needs_diversity: bool = False
    sub_queries: list[str] = field(default_factory=list)
    topic: str | None = None
    wants_meta: bool = False


def detect_query_intent(query: str) -> QueryIntent:
    q = (query or "").strip()
    q_lower = q.lower()

    explicit_files: list[str] = []
    for m in _FILENAME_RE.findall(q):
        norm = m.strip()
        if norm.lower() not in {f.lower() for f in explicit_files}:
            explicit_files.append(norm)

    is_compare = bool(_COMPARE_RE.search(q)) or len(explicit_files) >= 2
    is_summary = bool(_SUMMARY_RE.search(q)) and not is_compare
    mentions_history = bool(_HISTORICAL_RE.search(q))
    mentions_archived_file = any("2024" in f or "2023" in f or "old" in f.lower() for f in explicit_files)

    # Detect cross-document compound questions ("What are our X and Y?" / "X deadline and Y terms")
    is_cross_doc = False
    sub_queries: list[str] = []
    if is_compare:
        intent = "comparison"
        parts = re.split(r"\s+(?:and|vs\.?|versus|with|to)\s+", q, flags=re.IGNORECASE)
        sub_queries = [p.strip() for p in parts if len(p.strip()) >= 3]
    elif is_summary:
        intent = "summarization"
    elif len(re.findall(r"\b(?:policy|policies|terms|rules|limit|deadline|budget|fee|window|sop)\b", q_lower)) >= 2 and _CROSS_DOC_CUE_RE.search(q):
        is_cross_doc = True
        intent = "cross_document"
        parts = _CROSS_DOC_CUE_RE.split(q)
        sub_queries = [p.strip() for p in parts if len(p.strip()) >= 3]
    else:
        intent = "factual"

    include_archived = mentions_history or mentions_archived_file
    needs_diversity = is_compare or is_cross_doc

    return QueryIntent(
        intent=intent,
        include_archived=include_archived,
        explicit_files=explicit_files,
        needs_diversity=needs_diversity,
        sub_queries=sub_queries,
        topic=detect_domain_topic(q),
        wants_meta=is_query_about_meta_setup(q),
    )
