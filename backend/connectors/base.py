"""Connector interface and shared constants."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from backend.app.models import RemoteFile

GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
GOOGLE_FOLDER_MIME = "application/vnd.google-apps.folder"
PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TXT_MIME = "text/plain"

SUPPORTED_MIME_TYPES = {
    PDF_MIME,
    DOCX_MIME,
    TXT_MIME,
    GOOGLE_DOC_MIME,
}

EXT_TO_MIME = {
    ".pdf": PDF_MIME,
    ".docx": DOCX_MIME,
    ".txt": TXT_MIME,
    ".md": TXT_MIME,
}


class BaseConnector(ABC):
    """Abstract connector for listing and downloading files from a document source."""

    source_name: str

    @abstractmethod
    def list_files(self) -> list[RemoteFile]:
        """List all non-trashed files recursively under the configured root folder."""

    @abstractmethod
    def download_file(self, remote_file: RemoteFile, dest_dir: Path) -> Path:
        """Download (or export, for Google Docs) the file into dest_dir and return its path."""
