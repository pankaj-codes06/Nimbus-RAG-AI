"""Incremental sync pipeline connecting Drive -> Parse -> Dedup -> Chunk -> Embed -> Index."""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.app.cache import QueryCache
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.models import RemoteFile
from backend.connectors.base import BaseConnector, SUPPORTED_MIME_TYPES
from backend.connectors.gdrive import GoogleDriveConnector
from backend.connectors.local import LocalDriveConnector
from backend.embedding.embedder import BaseEmbedder
from backend.processing.chunker import chunk_document
from backend.processing.parser import DocumentParseError, parse_document
from backend.processing.security import classify_folder_metadata, is_canonical_preferred
from backend.search.hybrid import HybridRetriever

logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Strip absolute POSIX/Windows filesystem paths from error messages shown to users/DB.
_PATH_RE = re.compile(r"(?:/[A-Za-z0-9._-]+){2,}|[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)+[^\\/:*?\"<>|\r\n]*")


def _sanitize_error_reason(message: str, file_name: str = "") -> str:
    cleaned = _PATH_RE.sub(file_name or "<file>", str(message or "")).strip()
    return cleaned[:400] or "Document processing failed."


def build_connector(settings: Settings) -> BaseConnector:
    if settings.drive_mode == "gdrive":
        return GoogleDriveConnector(
            service_account_file=settings.google_service_account_file,
            oauth_credentials_file=settings.google_oauth_credentials_file,
            oauth_token_file=settings.google_oauth_token_file,
            folder_id=settings.google_drive_folder_id,
            folder_name=settings.google_drive_folder_name,
        )
    return LocalDriveConnector(
        root_path=settings.local_drive_path,
        manifest_path=settings.local_drive_manifest,
        source_label="gdrive",
    )


class SyncPipeline:
    """Coordinates incremental Drive syncing, parsing, deduplication, and index updates."""

    def __init__(
        self,
        settings: Settings,
        db: StateDB,
        connector: BaseConnector,
        embedder: BaseEmbedder,
        retriever: HybridRetriever,
        cache: QueryCache,
    ) -> None:
        self.settings = settings
        self.db = db
        self.connector = connector
        self.embedder = embedder
        self.retriever = retriever
        self.cache = cache
        self._sync_lock = threading.Lock()

    def load_existing_index(self) -> None:
        """Warm in-memory retriever from SQLite + persisted FAISS index on startup."""
        chunks = self.db.load_all_chunks()
        loaded = self.retriever.vector_store.load()
        db_chunk_ids = [c.chunk_id for c in chunks]
        if (
            loaded
            and self.retriever.vector_store.size == len(chunks)
            and self.retriever.vector_store.chunk_ids == db_chunk_ids
        ):
            self.retriever.set_chunks(chunks)
            logger.info("Loaded persisted index with %d chunks.", len(chunks))
        elif chunks:
            logger.info("Persisted index out of sync with DB; rebuilding %d chunks.", len(chunks))
            self.retriever.rebuild_index(chunks, batch_size=self.settings.embedding_batch_size)
        else:
            self.retriever.set_chunks([])

    def _index_or_skip_duplicate(
        self,
        remote: RemoteFile,
        local_path: Path,
        access_level: str,
        is_archived: bool,
        existing_version: int,
        owner_id: str = "default",
    ) -> tuple[str, str, int, bool, bool, list[str]]:
        """Parse, chunk, check exact content dedup (per owner), and persist document + chunks.

        Returns:
            (status, reason, chunk_count, used_ocr, injection_detected, warnings)
        """
        max_bytes = self.settings.max_file_size_bytes
        if max_bytes > 0 and local_path.exists() and local_path.stat().st_size > max_bytes:
            raise DocumentParseError(
                f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
            )

        parsed = parse_document(
            file_path=local_path,
            mime_type=remote.mime_type,
            ocr_enabled=self.settings.ocr_enabled,
            ocr_dpi=self.settings.ocr_dpi,
        )
        chunks, content_hash, any_injection = chunk_document(
            remote_file=remote,
            parsed=parsed,
            access_level=access_level,
            is_archived=is_archived,
            chunk_size=self.settings.chunk_size,
            chunk_overlap=self.settings.chunk_overlap,
            owner_id=owner_id,
        )

        # Exact content deduplication strictly WITHIN the same owner_id
        duplicates = self.db.find_active_by_hash(
            content_hash, exclude_doc_id=remote.doc_id, owner_id=owner_id
        )
        is_duplicate = False
        duplicate_of: str | None = None
        if duplicates:
            best_existing = min(
                duplicates,
                key=lambda d: is_canonical_preferred(d["folder_path"], d["file_name"]),
            )
            new_key = is_canonical_preferred(remote.folder_path, remote.file_name)
            existing_key = is_canonical_preferred(
                best_existing["folder_path"], best_existing["file_name"]
            )
            if existing_key <= new_key:
                is_duplicate = True
                duplicate_of = best_existing["doc_id"]
            else:
                # New document is preferred over existing canonical; demote old canonical
                self.db.upsert_document(
                    {
                        **best_existing,
                        "status": "skipped_duplicate",
                        "status_reason": f"Duplicate content of {remote.folder_path}/{remote.file_name}".strip("/"),
                        "is_duplicate": 1,
                        "duplicate_of_doc_id": remote.doc_id,
                        "chunk_count": 0,
                    }
                )
                self.db.delete_chunks_for_doc(best_existing["doc_id"], owner_id=owner_id)

        status = "skipped_duplicate" if is_duplicate else "indexed"
        reason = (
            f"Duplicate content of doc_id={duplicate_of}"
            if is_duplicate
            else ("OCR applied" if parsed.used_ocr else "Indexed successfully")
        )
        if any_injection:
            reason += " (prompt-injection neutralized)"

        self.db.upsert_document(
            {
                "doc_id": remote.doc_id,
                "owner_id": owner_id,
                "file_name": remote.file_name,
                "folder_path": remote.folder_path,
                "mime_type": remote.mime_type,
                "source": remote.source,
                "modified_time": remote.modified_time,
                "checksum": remote.checksum,
                "content_hash": content_hash,
                "size_bytes": remote.size_bytes,
                "status": status,
                "status_reason": reason,
                "access_level": access_level,
                "is_archived": int(is_archived),
                "is_duplicate": int(is_duplicate),
                "duplicate_of_doc_id": duplicate_of,
                "used_ocr": int(parsed.used_ocr),
                "injection_detected": int(any_injection),
                "chunk_count": 0 if is_duplicate else len(chunks),
                "local_path": str(local_path),
                "version": existing_version,
                "trashed": 0,
                "last_synced_at": _utc_now(),
            }
        )

        if is_duplicate:
            self.db.delete_chunks_for_doc(remote.doc_id, owner_id=owner_id)
            return status, reason, 0, parsed.used_ocr, any_injection, parsed.warnings

        self.db.replace_chunks(remote.doc_id, chunks, owner_id=owner_id)
        return status, reason, len(chunks), parsed.used_ocr, any_injection, parsed.warnings

    def _promote_duplicate_if_needed(self, trashed_doc_id: str, owner_id: str | None = None) -> str | None:
        """If a canonical document is deleted, promote one of its exact duplicates (same owner)."""
        dups = self.db.find_duplicates_of(trashed_doc_id, owner_id=owner_id)
        if not dups:
            return None
        winner = min(dups, key=lambda d: is_canonical_preferred(d["folder_path"], d["file_name"]))
        local_path = Path(winner["local_path"])
        if not local_path.exists():
            return None
        remote = RemoteFile(
            doc_id=winner["doc_id"],
            file_name=winner["file_name"],
            mime_type=winner["mime_type"],
            folder_path=winner["folder_path"],
            source=winner["source"],
            modified_time=winner["modified_time"],
            checksum=winner["checksum"],
            size_bytes=winner["size_bytes"],
        )
        try:
            self._index_or_skip_duplicate(
                remote=remote,
                local_path=local_path,
                access_level=winner["access_level"],
                is_archived=bool(winner["is_archived"]),
                existing_version=int(winner["version"]),
                owner_id=winner.get("owner_id") or owner_id or "default",
            )
            return winner["doc_id"]
        except Exception as exc:
            logger.warning("Failed to promote duplicate %s: %s", winner["doc_id"], exc)
            return None

    def run_sync(
        self,
        force_full: bool = False,
        folder_ids: list[str] | None = None,
        file_ids: list[str] | None = None,
        connector_override: BaseConnector | None = None,
        owner_id: str = "default",
    ) -> dict[str, Any]:
        """Run incremental sync against the active or overridden connector."""
        if not self._sync_lock.acquire(blocking=False):
            raise RuntimeError("A sync operation is already in progress.")

        active_connector = connector_override or self.connector
        started_at = _utc_now()
        try:
            raw_dir = Path(self.settings.raw_files_dir)
            raw_dir.mkdir(parents=True, exist_ok=True)

            if isinstance(active_connector, GoogleDriveConnector):
                remote_files = active_connector.list_files(
                    folder_ids=folder_ids or None,
                    file_ids=file_ids or None,
                )
            else:
                remote_files = active_connector.list_files()
            # Keep stable canonical ordering so non-Archive copies are processed first
            remote_files.sort(key=lambda f: is_canonical_preferred(f.folder_path, f.file_name))

            seen_ids: set[str] = set()
            existing_docs = {
                d["doc_id"]: d
                for d in self.db.list_documents(include_trashed=True, owner_id=owner_id)
            }

            added: list[dict[str, Any]] = []
            updated: list[dict[str, Any]] = []
            renamed: list[dict[str, Any]] = []
            deleted: list[dict[str, Any]] = []
            unchanged: list[str] = []
            duplicates: list[dict[str, Any]] = []
            skipped: list[dict[str, Any]] = []
            errors: list[dict[str, Any]] = []
            promoted: list[str] = []
            index_dirty = False

            for remote in remote_files:
                seen_ids.add(remote.doc_id)
                access_level, is_archived = classify_folder_metadata(
                    remote.folder_path,
                    self.settings.restricted_folder_set,
                    self.settings.archive_folder_set,
                )
                prev = existing_docs.get(remote.doc_id)

                # Skip unsupported MIME types cleanly (e.g., Office_Photo.png)
                if remote.mime_type not in SUPPORTED_MIME_TYPES:
                    reason = f"Unsupported MIME type: {remote.mime_type}"
                    try:
                        self.db.upsert_document(
                            {
                                "doc_id": remote.doc_id,
                                "owner_id": owner_id,
                                "file_name": remote.file_name,
                                "folder_path": remote.folder_path,
                                "mime_type": remote.mime_type,
                                "source": remote.source,
                                "modified_time": remote.modified_time,
                                "checksum": remote.checksum,
                                "content_hash": "",
                                "size_bytes": remote.size_bytes,
                                "status": "skipped_unsupported",
                                "status_reason": reason,
                                "access_level": access_level,
                                "is_archived": int(is_archived),
                                "is_duplicate": 0,
                                "duplicate_of_doc_id": None,
                                "used_ocr": 0,
                                "injection_detected": 0,
                                "chunk_count": 0,
                                "local_path": "",
                                "version": 1,
                                "trashed": 0,
                                "last_synced_at": _utc_now(),
                            }
                        )
                    except PermissionError:
                        errors.append(
                            {
                                "doc_id": remote.doc_id,
                                "file_name": remote.file_name,
                                "folder_path": remote.folder_path,
                                "status": "error",
                                "reason": "This document ID is already registered under another account.",
                            }
                        )
                        continue
                    skipped.append(
                        {
                            "doc_id": remote.doc_id,
                            "file_name": remote.file_name,
                            "folder_path": remote.folder_path,
                            "status": "skipped_unsupported",
                            "reason": reason,
                        }
                    )
                    continue

                # Check for unchanged / renamed-only active docs
                if prev and not prev["trashed"] and not force_full:
                    same_content = bool(remote.checksum) and prev["checksum"] == remote.checksum
                    same_name = prev["file_name"] == remote.file_name
                    same_folder = prev["folder_path"] == remote.folder_path

                    if same_content and same_name and same_folder:
                        unchanged.append(remote.file_name)
                        continue

                    if same_content and (not same_name or not same_folder):
                        old_name = prev["file_name"]
                        old_folder = prev["folder_path"]
                        self.db.update_document_rename(
                            doc_id=remote.doc_id,
                            file_name=remote.file_name,
                            folder_path=remote.folder_path,
                            access_level=access_level,
                            is_archived=is_archived,
                            modified_time=remote.modified_time,
                            owner_id=owner_id,
                        )
                        renamed.append(
                            {
                                "doc_id": remote.doc_id,
                                "old_name": old_name,
                                "new_name": remote.file_name,
                                "old_folder": old_folder,
                                "new_folder": remote.folder_path,
                            }
                        )
                        index_dirty = True
                        continue

                # New or modified file -> download, parse, chunk, dedup
                is_update = prev is not None and not prev["trashed"]
                next_version = (int(prev["version"]) + 1) if is_update else 1
                try:
                    local_path = active_connector.download_file(remote, raw_dir)
                    status, reason, chunk_count, used_ocr, inj_found, warnings = (
                        self._index_or_skip_duplicate(
                            remote=remote,
                            local_path=local_path,
                            access_level=access_level,
                            is_archived=is_archived,
                            existing_version=next_version,
                            owner_id=owner_id,
                        )
                    )
                    entry = {
                        "doc_id": remote.doc_id,
                        "file_name": remote.file_name,
                        "folder_path": remote.folder_path,
                        "status": status,
                        "reason": reason,
                        "chunks": chunk_count,
                        "used_ocr": used_ocr,
                        "injection_detected": inj_found,
                        "warnings": warnings,
                    }
                    if status == "skipped_duplicate":
                        duplicates.append(entry)
                    elif is_update:
                        updated.append(entry)
                        index_dirty = True
                    else:
                        added.append(entry)
                        index_dirty = True

                except PermissionError:
                    errors.append(
                        {
                            "doc_id": remote.doc_id,
                            "file_name": remote.file_name,
                            "folder_path": remote.folder_path,
                            "status": "error",
                            "reason": "This document ID is already registered under another account.",
                        }
                    )
                except DocumentParseError as exc:
                    status = exc.status_code
                    reason = _sanitize_error_reason(str(exc), file_name=remote.file_name)
                    try:
                        self.db.upsert_document(
                            {
                                "doc_id": remote.doc_id,
                                "owner_id": owner_id,
                                "file_name": remote.file_name,
                                "folder_path": remote.folder_path,
                                "mime_type": remote.mime_type,
                                "source": remote.source,
                                "modified_time": remote.modified_time,
                                "checksum": remote.checksum,
                                "content_hash": "",
                                "size_bytes": remote.size_bytes,
                                "status": status,
                                "status_reason": reason,
                                "access_level": access_level,
                                "is_archived": int(is_archived),
                                "is_duplicate": 0,
                                "duplicate_of_doc_id": None,
                                "used_ocr": 0,
                                "injection_detected": 0,
                                "chunk_count": 0,
                                "local_path": "",
                                "version": next_version,
                                "trashed": 0,
                                "last_synced_at": _utc_now(),
                            }
                        )
                    except PermissionError:
                        errors.append(
                            {
                                "doc_id": remote.doc_id,
                                "file_name": remote.file_name,
                                "folder_path": remote.folder_path,
                                "status": "error",
                                "reason": "This document ID is already registered under another account.",
                            }
                        )
                        continue
                    item = {
                        "doc_id": remote.doc_id,
                        "file_name": remote.file_name,
                        "folder_path": remote.folder_path,
                        "status": status,
                        "reason": reason,
                    }
                    if status == "error":
                        errors.append(item)
                    else:
                        skipped.append(item)
                except Exception as exc:
                    logger.exception("Unexpected error syncing %s", remote.file_name)
                    errors.append(
                        {
                            "doc_id": remote.doc_id,
                            "file_name": remote.file_name,
                            "folder_path": remote.folder_path,
                            "status": "error",
                            "reason": _sanitize_error_reason(str(exc), file_name=remote.file_name),
                        }
                    )

            # Detect deleted / trashed files ONLY during full root syncs.
            # Selective folder_ids / file_ids syncs must NEVER trash documents outside that scope!
            is_selective_sync = bool(folder_ids or file_ids)
            if not is_selective_sync:
                for doc_id, prev in existing_docs.items():
                    if prev["trashed"]:
                        continue
                    if doc_id not in seen_ids:
                        was_indexed = prev["status"] == "indexed"
                        self.db.mark_document_trashed(doc_id, owner_id=owner_id)
                        deleted.append(
                            {
                                "doc_id": doc_id,
                                "file_name": prev["file_name"],
                                "folder_path": prev["folder_path"],
                            }
                        )
                        if was_indexed:
                            index_dirty = True
                            promoted_id = self._promote_duplicate_if_needed(doc_id, owner_id=owner_id)
                            if promoted_id:
                                promoted.append(promoted_id)

            # Rebuild vector + BM25 index & invalidate query cache if anything changed
            if index_dirty or force_full:
                all_chunks = self.db.load_all_chunks()
                self.retriever.rebuild_index(
                    all_chunks, batch_size=self.settings.embedding_batch_size
                )
                sync_version = self.db.bump_sync_version()
                self.cache.clear()
            else:
                sync_version = self.db.get_sync_version()

            finished_at = _utc_now()
            total_chunks = self.db.count_chunks_for_owner(owner_id)
            summary = {
                "source": active_connector.source_name,
                "sync_version": sync_version,
                "total_remote_files": len(remote_files),
                "total_indexed_chunks": total_chunks,
                "counts": {
                    "added": len(added),
                    "updated": len(updated),
                    "renamed": len(renamed),
                    "deleted": len(deleted),
                    "unchanged": len(unchanged),
                    "duplicates": len(duplicates),
                    "skipped": len(skipped),
                    "errors": len(errors),
                    "promoted_duplicates": len(promoted),
                },
                "added": added,
                "updated": updated,
                "renamed": renamed,
                "deleted": deleted,
                "unchanged": unchanged,
                "duplicates": duplicates,
                "skipped": skipped,
                "errors": errors,
                "promoted_duplicates": promoted,
                "started_at": started_at,
                "finished_at": finished_at,
            }
            self.db.record_sync_run(
                started_at=started_at,
                finished_at=finished_at,
                source=active_connector.source_name,
                sync_version=sync_version,
                summary=summary,
                owner_id=owner_id,
            )
            return summary
        finally:
            self._sync_lock.release()
