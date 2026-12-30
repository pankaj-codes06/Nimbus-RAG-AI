"""Shared domain models for documents, chunks, search results, and sync reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RemoteFile:
    """Represents a file discovered by a Drive connector."""

    doc_id: str
    file_name: str
    mime_type: str
    folder_path: str  # e.g. "Policies", "HR", "Edge_Cases", "" for root
    source: str  # "gdrive" or "local"
    modified_time: str  # ISO-8601 string
    checksum: str  # md5Checksum or sha256 or revision hash
    size_bytes: int = 0
    is_google_doc: bool = False
    trashed: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedPage:
    """A logical page/section of extracted text preserving tables and page numbers."""

    page_number: int
    text: str
    used_ocr: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedDocument:
    """Result of parsing a raw document into normalized page content."""

    pages: list[ParsedPage]
    encoding: str = "utf-8"
    used_ocr: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.text.strip())


@dataclass
class DocumentChunk:
    """A single indexed chunk with rich metadata."""

    chunk_id: str
    doc_id: str
    file_name: str
    source: str
    folder_path: str
    mime_type: str
    text: str  # Original cleaned chunk text (display / indexing)
    sanitized_text: str  # Injection-fenced text safe for LLM consumption
    page_number: int
    chunk_index: int
    section: str
    content_hash: str
    access_level: str = "public"  # "public" | "restricted"
    is_archived: bool = False
    is_table: bool = False
    injection_detected: bool = False
    injection_matches: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    owner_id: str = "default"

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "doc_id": self.doc_id,
            "owner_id": self.owner_id,
            "file_name": self.file_name,
            "source": self.source,
            "folder_path": self.folder_path,
            "mime_type": self.mime_type,
            "text": self.text,
            "sanitized_text": self.sanitized_text,
            "page_number": self.page_number,
            "chunk_index": self.chunk_index,
            "section": self.section,
            "content_hash": self.content_hash,
            "access_level": self.access_level,
            "is_archived": self.is_archived,
            "is_table": self.is_table,
            "injection_detected": self.injection_detected,
            "injection_matches": self.injection_matches,
            "metadata": self.metadata,
        }


@dataclass
class SearchResult:
    """A scored chunk returned by the hybrid retriever."""

    chunk: DocumentChunk
    score: float  # Fused RRF score
    cosine_score: float = 0.0
    bm25_score: float = 0.0
    term_coverage: float = 0.0
    rank: int = 0
