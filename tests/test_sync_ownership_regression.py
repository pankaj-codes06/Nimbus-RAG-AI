"""Regression tests for sync ownership conflicts, partial failures, chunk/doc consistency, and path sanitization."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.cache import QueryCache
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.models import DocumentChunk, RemoteFile
from backend.app.pipeline import SyncPipeline, _sanitize_error_reason, build_connector
from backend.connectors.gdrive import GoogleDriveConnector
from backend.embedding.embedder import HashFallbackEmbedder
from backend.search.hybrid import HybridRetriever
from backend.search.vector_store import FAISSStore


def _make_app(tmp_path: Path):
    d = tmp_path / "data"
    drive_dir = tmp_path / "drive"
    drive_dir.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(drive_dir),
        embedding_provider="hash_fallback",
        llm_provider="extractive",
        auth_required=True,
        allow_public_registration=True,
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    app = create_app(settings)
    return app, settings, drive_dir


def _register(client: TestClient, email: str):
    r = client.post("/auth/register", json={"email": email, "password": "StrongPassword!1"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]


def test_sync_unsupported_and_corrupt_conflicts_do_not_500_or_hide_new_docs(tmp_path: Path):
    """Exact reproduction of Office_Photo.png + Corrupt_Report.pdf + indexed doc owned by 'default'."""
    app, settings, _ = _make_app(tmp_path)
    client = TestClient(app)
    headers, user = _register(client, "user@example.com")

    db = StateDB(settings.sqlite_db_path)
    # Seed legacy 'default' rows matching the real Drive scenario
    for did, fname, mime, status in [
        ("legacy_img_1", "Office_Photo.png", "image/png", "skipped_unsupported"),
        ("legacy_pdf_1", "Corrupt_Report.pdf", "application/pdf", "error"),
        ("legacy_doc_1", "Existing_SOP.txt", "text/plain", "indexed"),
    ]:
        db.upsert_document(
            {
                "doc_id": did,
                "owner_id": "default",
                "file_name": fname,
                "mime_type": mime,
                "source": "gdrive",
                "status": status,
            }
        )

    corrupt_src = tmp_path / "bad.pdf"
    corrupt_src.write_bytes(b"not a real pdf")
    good_src = tmp_path / "good.txt"
    good_src.write_text("Brand new user policy: support hours are 9 AM to 6 PM.", encoding="utf-8")

    class _MixedFakeDrive(GoogleDriveConnector):
        def list_files(self, folder_ids=None, file_ids=None):
            return [
                RemoteFile("legacy_img_1", "Office_Photo.png", "image/png", "Edge_Cases", "gdrive", "", "chk1", 10),
                RemoteFile("legacy_pdf_1", "Corrupt_Report.pdf", "application/pdf", "Edge_Cases", "gdrive", "", "chk2", 14),
                RemoteFile("legacy_doc_1", "Existing_SOP.txt", "text/plain", "SOPs", "gdrive", "", "chk3", 12),
                RemoteFile("user_good_1", "User_Policy.txt", "text/plain", "Policies", "gdrive", "", "chk4", 55),
            ]

        def download_file(self, remote_file: RemoteFile, dest_dir: Path) -> Path:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out = dest_dir / f"{remote_file.doc_id}__{remote_file.file_name}"
            if remote_file.doc_id == "legacy_pdf_1":
                shutil.copy2(corrupt_src, out)
            else:
                shutil.copy2(good_src, out)
            return out

    # Inject fake connector for this user via container
    client.get("/health")  # ensure lifespan initialized
    # Use direct SyncPipeline check on the exact same DB so TestClient uses identical state
    emb = HashFallbackEmbedder(dimension=384)
    ret = HybridRetriever(emb, FAISSStore(settings.faiss_index_path, 384))
    pipe = SyncPipeline(settings, db, build_connector(settings), emb, ret, QueryCache(enabled=False))

    summary = pipe.run_sync(connector_override=_MixedFakeDrive(), owner_id=user["user_id"])
    # No unhandled PermissionError / 500! Good file succeeded, 3 legacy conflicts reported cleanly
    assert summary["counts"]["added"] == 1
    assert summary["counts"]["errors"] == 3
    assert summary["total_indexed_chunks"] == 1
    for err in summary["errors"]:
        assert "/Users/" not in err["reason"]
        assert "already registered under another account" in err["reason"].lower()

    # Documents & Overview counts agree strictly for this user
    docs = client.get("/documents", headers=headers).json()["documents"]
    assert [d["doc_id"] for d in docs] == ["user_good_1"]
    status = client.get("/sync-status", headers=headers).json()
    assert status["indexed_chunks"] == 1
    health = client.get("/health", headers=headers).json()
    assert health["indexed_chunks"] == 1

    # Repeated sync does NOT duplicate User_Policy.txt
    summary2 = pipe.run_sync(connector_override=_MixedFakeDrive(), owner_id=user["user_id"])
    assert summary2["counts"]["added"] == 0
    assert summary2["counts"]["unchanged"] == 1
    assert len(client.get("/documents", headers=headers).json()["documents"]) == 1

    # Legacy 'default' docs stay untouched and invisible to this user
    assert db.get_document("legacy_doc_1", owner_id="default")["file_name"] == "Existing_SOP.txt"


def test_chunk_count_ignores_mismatched_chunk_document_owners(tmp_path: Path):
    """If a chunk row has a different owner_id than its parent document, it must NOT inflate counts."""
    db = StateDB(str(tmp_path / "mismatch.db"))
    db.upsert_document(
        {
            "doc_id": "doc_default",
            "owner_id": "default",
            "file_name": "Legacy.txt",
            "mime_type": "text/plain",
            "source": "gdrive",
            "status": "indexed",
            "chunk_count": 1,
        }
    )
    bad_chunk = DocumentChunk(
        chunk_id="doc_default::0",
        doc_id="doc_default",
        owner_id="usr_standard",
        file_name="Legacy.txt",
        source="gdrive",
        folder_path="",
        mime_type="text/plain",
        text="Legacy text",
        sanitized_text="Legacy text",
        page_number=1,
        chunk_index=0,
        section="General",
        content_hash="h",
    )
    # Bypass replace_chunks guard with direct SQL to reproduce pre-Phase-3 live DB corruption
    with db._tx() as conn:
        conn.execute(
            """
            INSERT INTO chunks (
                chunk_id, doc_id, owner_id, file_name, source, folder_path, mime_type,
                text, sanitized_text, page_number, chunk_index, section, content_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bad_chunk.chunk_id, bad_chunk.doc_id, bad_chunk.owner_id,
                bad_chunk.file_name, bad_chunk.source, "", bad_chunk.mime_type,
                bad_chunk.text, bad_chunk.sanitized_text, 1, 0, "General", "h",
            ),
        )

    assert db.list_documents(owner_id="usr_standard") == []
    assert db.count_chunks_for_owner("usr_standard") == 0
    assert db.load_all_chunks(owner_id="usr_standard") == []


def test_error_reason_sanitizes_server_paths():
    raw = "Failed to open PDF: Failed to open file '/Users/pankajkumar/AI-Project2/data/raw_files/1T0JO__Corrupt_Report.pdf' as type pdf."
    cleaned = _sanitize_error_reason(raw, file_name="Corrupt_Report.pdf")
    assert "/Users/" not in cleaned
    assert "AI-Project2" not in cleaned
    assert "Corrupt_Report.pdf" in cleaned
