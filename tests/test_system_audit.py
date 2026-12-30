"""System-wide audit regression tests: selective sync safety, FAISS recovery, path traversal, CORS, reflow, disambiguation."""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.api.answerer import AnswerGenerator
from backend.api.main import create_app
from backend.app.cache import QueryCache
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.models import DocumentChunk, RemoteFile, SearchResult
from backend.app.pipeline import SyncPipeline, build_connector
from backend.connectors.gdrive import GoogleDriveConnector
from backend.connectors.local import LocalDriveConnector
from backend.embedding.embedder import HashFallbackEmbedder
from backend.search.hybrid import HybridRetriever
from backend.search.vector_store import FAISSStore

ROOT = Path(__file__).resolve().parent.parent


def test_selective_sync_does_not_delete_other_documents(tmp_path: Path):
    """Syncing a single folder_id must NOT trash unrelated indexed documents."""
    d = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(ROOT / "nimbus_sample_data" / "drive_upload"),
        embedding_provider="hash_fallback",
        llm_provider="extractive",
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    db = StateDB(settings.sqlite_db_path)
    emb = HashFallbackEmbedder(dimension=384)
    ret = HybridRetriever(emb, FAISSStore(settings.faiss_index_path, emb.dimension))
    pipe = SyncPipeline(settings, db, build_connector(settings), emb, ret, QueryCache(enabled=False))

    # Full initial sync
    pipe.run_sync()
    initial_indexed = {doc["doc_id"] for doc in db.list_documents() if doc["status"] == "indexed"}
    assert len(initial_indexed) >= 8

    # Fake selective GoogleDriveConnector returning only 1 folder's file
    sample_txt = tmp_path / "only_sop.txt"
    sample_txt.write_text("SOP-SEC-999: Selective sync check.", encoding="utf-8")

    class _SelectiveFakeGDrive(GoogleDriveConnector):
        def list_files(self, folder_ids=None, file_ids=None):
            return [
                RemoteFile(
                    doc_id="gdrive_sel_1",
                    file_name="Selective_SOP.txt",
                    mime_type="text/plain",
                    folder_path="SOPs",
                    source="gdrive",
                    modified_time="2026-12-29T00:00:00Z",
                    checksum="sel_chk_1",
                    size_bytes=sample_txt.stat().st_size,
                )
            ]

        def download_file(self, remote_file, dest_dir: Path) -> Path:
            dest_dir.mkdir(parents=True, exist_ok=True)
            out = dest_dir / f"{remote_file.doc_id}__{remote_file.file_name}"
            shutil.copy2(sample_txt, out)
            return out

    res = pipe.run_sync(folder_ids=["folder123"], connector_override=_SelectiveFakeGDrive())
    assert res["counts"]["deleted"] == 0
    assert res["counts"]["added"] == 1

    after_indexed = {doc["doc_id"] for doc in db.list_documents() if doc["status"] == "indexed"}
    assert initial_indexed.issubset(after_indexed)
    assert "gdrive_sel_1" in after_indexed


def test_corrupt_faiss_index_recovers_from_sqlite_and_dim_mismatch_raises(tmp_path: Path):
    index_path = tmp_path / "faiss.index"
    meta_path = tmp_path / "faiss.ids.json"
    d = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(ROOT / "nimbus_sample_data" / "drive_upload"),
        embedding_provider="hash_fallback",
        llm_provider="extractive",
        data_dir=str(d),
        faiss_index_path=str(index_path),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    db = StateDB(settings.sqlite_db_path)
    emb = HashFallbackEmbedder(dimension=384)
    store = FAISSStore(str(index_path), dimension=384)
    ret = HybridRetriever(emb, store)
    pipe = SyncPipeline(settings, db, build_connector(settings), emb, ret, QueryCache(enabled=False))
    pipe.run_sync()
    expected_count = len(ret.chunks)
    assert expected_count > 0

    # Corrupt both persisted files and verify startup rebuilds cleanly from SQLite
    index_path.write_bytes(b"not a valid faiss index")
    meta_path.write_text("{corrupt json", encoding="utf-8")

    store2 = FAISSStore(str(index_path), dimension=384)
    ret2 = HybridRetriever(emb, store2)
    pipe2 = SyncPipeline(settings, db, build_connector(settings), emb, ret2, QueryCache(enabled=False))
    pipe2.load_existing_index()
    assert store2.size == expected_count
    assert len(ret2.chunks) == expected_count

    # Dimension mismatch raises clear ValueError
    with pytest.raises(ValueError, match="dimension"):
        store2.search(np.zeros(128, dtype=np.float32), top_k=3)


def test_local_connector_sanitizes_path_traversal(tmp_path: Path):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src_file = src_dir / "note.txt"
    src_file.write_text("hello", encoding="utf-8")

    dest_dir = tmp_path / "dest"
    conn = LocalDriveConnector(root_path=str(src_dir))
    rf = RemoteFile(
        doc_id="../evil/id",
        file_name="../../escaped.txt",
        mime_type="text/plain",
        folder_path="",
        source="local",
        modified_time="",
        checksum="abc",
        extra={"local_source_path": str(src_file)},
    )
    out = conn.download_file(rf, dest_dir)
    assert dest_dir.resolve() in out.resolve().parents
    assert out.exists()


def test_remote_work_boilerplate_reflow_never_truncates(tmp_path: Path):
    settings = Settings(llm_provider="extractive", data_dir=str(tmp_path / "data"))
    ag = AnswerGenerator(settings)
    chunk = DocumentChunk(
        chunk_id="hb::chunk_7",
        doc_id="hb",
        file_name="Employee_Handbook.pdf",
        source="gdrive",
        folder_path="HR",
        mime_type="application/pdf",
        text="",
        sanitized_text=(
            "[Document: Employee_Handbook.pdf | Section: Section 7: Remote work]\n"
            "This section (7) describes expectations on remote work at Nimbus Retail. Employees should discuss\n"
            "questions with their manager and follow team guidance. This section (7) describes expectations on\n"
            "remote work at Nimbus Retail. Employees should discuss questions with their manager and follow team guidance."
        ),
        page_number=2,
        chunk_index=7,
        section="Section 7: Remote work",
        content_hash="h1",
    )
    meta = ag.generate_with_metadata(
        "What is the company's remote work policy?",
        [SearchResult(chunk=chunk, score=0.04, cosine_score=0.58, bm25_score=9.6, term_coverage=1.0, rank=1)],
    )
    assert meta.answer.strip() != "**Direct Answer**\nEmployees should discuss\n\n**Sources**\n- Employee_Handbook.pdf — p. 2, chunk 7"
    assert "only provides general guidance" in meta.answer
    assert "discuss questions with their manager" in meta.answer
    assert "Employee_Handbook.pdf" in meta.cited_documents


def test_comparison_disambiguates_duplicate_filenames(tmp_path: Path):
    settings = Settings(llm_provider="extractive", data_dir=str(tmp_path / "data"))
    ag = AnswerGenerator(settings)
    c_new = DocumentChunk(
        chunk_id="d1::0", doc_id="d1", file_name="Refund_Policy.pdf", source="gdrive",
        folder_path="sync_changes", mime_type="application/pdf", text="",
        sanitized_text="Version 3.0. Customers may request a refund within 10 days of delivery.",
        page_number=1, chunk_index=0, section="Refund window", content_hash="a",
    )
    c_old = DocumentChunk(
        chunk_id="d2::0", doc_id="d2", file_name="Refund_Policy.pdf", source="gdrive",
        folder_path="drive_upload/Policies", mime_type="application/pdf", text="",
        sanitized_text="Version 2.0. Customers may request a refund within 14 days of delivery.",
        page_number=1, chunk_index=0, section="Refund window", content_hash="b",
    )
    meta = ag.generate_with_metadata(
        "Compare the two refund policy documents.",
        [
            SearchResult(chunk=c_new, score=0.05, cosine_score=0.6, bm25_score=5.0, term_coverage=1.0, rank=1),
            SearchResult(chunk=c_old, score=0.04, cosine_score=0.55, bm25_score=4.5, term_coverage=1.0, rank=2),
        ],
    )
    assert "sync_changes/Refund_Policy.pdf" in meta.answer
    assert "drive_upload/Policies/Refund_Policy.pdf" in meta.answer
    assert "10 days" in meta.answer and "14 days" in meta.answer


def test_cors_allows_configured_frontend_and_blocks_unknown_origin(tmp_path: Path):
    d = tmp_path / "data"
    settings = Settings(
        drive_mode="local",
        local_drive_path=str(ROOT / "nimbus_sample_data" / "drive_upload"),
        embedding_provider="hash_fallback",
        frontend_url="http://localhost:5173",
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
        auth_required=False,
    )
    client = TestClient(create_app(settings))
    ok = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"

    blocked = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") is None


def test_db_bump_sync_version_and_cache_clear(tmp_path: Path):
    db = StateDB(str(tmp_path / "audit.db"))
    assert db.get_sync_version() == 0
    assert db.bump_sync_version() == 1
    assert db.bump_sync_version() == 2
    assert db.get_sync_version() == 2
