"""Local folder mirror connector simulating Google Drive semantics (IDs, versions, trash)."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from backend.app.models import RemoteFile
from backend.connectors.base import BaseConnector, EXT_TO_MIME


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _stable_doc_id(rel_path: str) -> str:
    digest = hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:16]
    return f"local_{digest}"


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "application/octet-stream"


class LocalDriveConnector(BaseConnector):
    """Mirrors a local directory tree (e.g., nimbus_sample_data/drive_upload) as a Drive source.

    Optional JSON manifest format (maps relative path -> explicit Drive metadata):
    {
      "Policies/Refund_Policy.pdf": {"doc_id": "gdrive_001", "trashed": false},
      "HR/Leave_Policy.docx": {"doc_id": "gdrive_002", "trashed": true}
    }
    This allows testing exact Drive EDIT (same doc_id), RENAME (same doc_id), and DELETE (trash)
    scenarios locally without live Google Drive credentials.
    """

    source_name = "gdrive"

    def __init__(
        self,
        root_path: str,
        manifest_path: str = "",
        source_label: str = "gdrive",
    ) -> None:
        self.root_path = Path(root_path).resolve()
        self.manifest_path = Path(manifest_path).resolve() if manifest_path else None
        self.source_name = source_label

    def _load_manifest(self) -> dict[str, dict]:
        if self.manifest_path and self.manifest_path.exists():
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        default_manifest = self.root_path / ".drive_manifest.json"
        if default_manifest.exists():
            return json.loads(default_manifest.read_text(encoding="utf-8"))
        return {}

    def list_files(self) -> list[RemoteFile]:
        if not self.root_path.exists():
            raise FileNotFoundError(f"Local Drive folder does not exist: {self.root_path}")

        manifest = self._load_manifest()
        files: list[RemoteFile] = []

        for path in sorted(self.root_path.rglob("*")):
            if not path.is_file():
                continue
            if path.name.startswith("."):
                continue

            rel_path = path.relative_to(self.root_path).as_posix()
            meta = manifest.get(rel_path, {})
            if meta.get("trashed", False):
                continue

            folder_path = path.relative_to(self.root_path).parent.as_posix()
            if folder_path == ".":
                folder_path = ""

            stat = path.stat()
            modified_time = datetime.fromtimestamp(
                stat.st_mtime, tz=timezone.utc
            ).isoformat()
            doc_id = meta.get("doc_id") or _stable_doc_id(rel_path)
            mime_type = meta.get("mime_type") or _guess_mime(path)
            is_google_doc = bool(meta.get("is_google_doc", False))

            files.append(
                RemoteFile(
                    doc_id=doc_id,
                    file_name=meta.get("file_name") or path.name,
                    mime_type=mime_type,
                    folder_path=folder_path,
                    source=self.source_name,
                    modified_time=modified_time,
                    checksum=_file_sha256(path),
                    size_bytes=stat.st_size,
                    is_google_doc=is_google_doc,
                    trashed=False,
                    extra={"local_source_path": str(path), "rel_path": rel_path},
                )
            )
        return files

    def download_file(self, remote_file: RemoteFile, dest_dir: Path) -> Path:
        src = Path(remote_file.extra["local_source_path"])
        dest_root = dest_dir.resolve()
        dest_root.mkdir(parents=True, exist_ok=True)
        safe_id = re.sub(r"[^A-Za-z0-9_-]+", "_", remote_file.doc_id).strip("_") or "doc"
        safe_name = re.sub(r"[^A-Za-z0-9._() -]+", "_", remote_file.file_name).strip(" ._") or "document"
        dest = (dest_root / f"{safe_id}__{safe_name}").resolve()
        if dest_root not in dest.parents:
            raise ValueError(f"Unsafe destination path for document: {remote_file.file_name}")
        shutil.copy2(src, dest)
        return dest
