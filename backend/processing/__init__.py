"""Document processing package."""

from backend.processing.chunker import chunk_document
from backend.processing.cleaner import compute_content_hash, normalize_text
from backend.processing.parser import (
    CorruptDocumentError,
    DocumentParseError,
    EmptyDocumentError,
    EncryptedDocumentError,
    UnsupportedDocumentError,
    parse_document,
)
from backend.processing.security import (
    classify_folder_metadata,
    detect_and_sanitize_injection,
    is_canonical_preferred,
    role_can_access_restricted,
)

__all__ = [
    "chunk_document",
    "classify_folder_metadata",
    "compute_content_hash",
    "CorruptDocumentError",
    "detect_and_sanitize_injection",
    "DocumentParseError",
    "EmptyDocumentError",
    "EncryptedDocumentError",
    "is_canonical_preferred",
    "normalize_text",
    "parse_document",
    "role_can_access_restricted",
    "UnsupportedDocumentError",
]
