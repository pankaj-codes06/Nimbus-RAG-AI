"""Phase 3 final security, RBAC, isolation, path-leakage, and backup/restore regression tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.models import DocumentChunk
from backend.connectors.gdrive import inspect_oauth_client_config, user_token_path


def _prod_client(tmp_path: Path, **overrides):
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
        google_oauth_token_file=str(d / "gdrive_token.json"),
        **overrides,
    )
    return TestClient(create_app(settings)), settings, drive_dir


def _register(client: TestClient, email: str, password: str = "StrongPass123!"):
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()["user"]


def test_upsert_and_replace_chunks_block_cross_user_doc_id_collision(tmp_path: Path):
    db = StateDB(str(tmp_path / "iso.db"))
    db.upsert_document(
        {
            "doc_id": "shared_id_1",
            "owner_id": "user_a",
            "file_name": "A_Doc.txt",
            "mime_type": "text/plain",
            "source": "gdrive",
            "status": "indexed",
        }
    )
    chunk_a = DocumentChunk(
        chunk_id="shared_id_1::0",
        doc_id="shared_id_1",
        owner_id="user_a",
        file_name="A_Doc.txt",
        source="gdrive",
        folder_path="",
        mime_type="text/plain",
        text="Secret A",
        sanitized_text="Secret A",
        page_number=1,
        chunk_index=0,
        section="General",
        content_hash="hash_a",
    )
    db.replace_chunks("shared_id_1", [chunk_a], owner_id="user_a")

    with pytest.raises(PermissionError):
        db.upsert_document(
            {
                "doc_id": "shared_id_1",
                "owner_id": "user_b",
                "file_name": "Evil.txt",
                "mime_type": "text/plain",
                "source": "gdrive",
                "status": "indexed",
            }
        )

    with pytest.raises(PermissionError):
        db.replace_chunks("shared_id_1", [], owner_id="user_b")

    # User A's document and chunk must remain untouched
    assert db.get_document("shared_id_1", owner_id="user_a")["file_name"] == "A_Doc.txt"
    assert len(db.get_chunks_for_doc("shared_id_1", owner_id="user_a")) == 1


def test_cache_clear_requires_admin_when_auth_enabled(tmp_path: Path):
    client, settings, _ = _prod_client(
        tmp_path,
        bootstrap_admin_email="admin@example.com",
        bootstrap_admin_password="AdminStrongPass!99",
    )
    std_headers, _ = _register(client, "member@example.com")
    # Standard user MUST get 403 Forbidden
    assert client.post("/cache/clear", headers=std_headers).status_code == 403

    # Admin user succeeds
    login = client.post(
        "/auth/login",
        json={"email": "admin@example.com", "password": "AdminStrongPass!99"},
    )
    assert login.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.post("/cache/clear", headers=admin_headers).status_code == 200


def test_health_hides_global_counts_and_cache_from_unauthenticated_callers(tmp_path: Path):
    client, _, _ = _prod_client(
        tmp_path,
        bootstrap_admin_email="admin@example.com",
        bootstrap_admin_password="AdminStrongPass!99",
    )
    anon = client.get("/health").json()
    assert anon["status"] == "ok"
    assert "indexed_chunks" not in anon
    assert "cache" not in anon

    std_headers, _ = _register(client, "viewer@example.com")
    viewer_h = client.get("/health", headers=std_headers).json()
    assert viewer_h["indexed_chunks"] == 0
    assert "cache" not in viewer_h

    admin_tok = client.post(
        "/auth/login",
        json={"email": "admin@example.com", "password": "AdminStrongPass!99"},
    ).json()["token"]
    admin_h = client.get("/health", headers={"Authorization": f"Bearer {admin_tok}"}).json()
    assert "indexed_chunks" in admin_h and "cache" in admin_h


def test_bootstrap_admin_refuses_to_promote_existing_standard_user(tmp_path: Path):
    d = tmp_path / "data"
    s1 = Settings(
        drive_mode="local",
        local_drive_path=str(tmp_path),
        embedding_provider="hash_fallback",
        auth_required=True,
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    c1 = TestClient(create_app(s1))
    _, user = _register(c1, "existing@example.com")
    assert user["role"] == "standard"

    # Restarting with BOOTSTRAP_ADMIN_EMAIL pointing at existing standard user MUST NOT promote them
    s2 = Settings(
        drive_mode="local",
        local_drive_path=str(tmp_path),
        embedding_provider="hash_fallback",
        auth_required=True,
        bootstrap_admin_email="existing@example.com",
        bootstrap_admin_password="NewPassword123!",
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
    )
    c2 = TestClient(create_app(s2))
    login = c2.post("/auth/login", json={"email": "existing@example.com", "password": "StrongPass123!"})
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "standard"


def test_missing_oauth_credentials_does_not_leak_filesystem_path(tmp_path: Path):
    secret_path = str(tmp_path / "private_dir" / "secret_oauth_file.json")
    info = inspect_oauth_client_config(secret_path)
    assert info["exists"] is False
    assert secret_path not in (info["error"] or "")
    assert "private_dir" not in (info["error"] or "")


def test_sqlite_backup_and_restore_preserves_data_and_integrity(tmp_path: Path):
    src_path = tmp_path / "src.db"
    bak_path = tmp_path / "src.bak.db"
    restored_path = tmp_path / "restored.db"

    db = StateDB(str(src_path))
    db.upsert_document(
        {
            "doc_id": "d_bak_1",
            "owner_id": "usr_1",
            "file_name": "Policy.pdf",
            "mime_type": "application/pdf",
            "source": "gdrive",
            "status": "indexed",
        }
    )

    sconn = sqlite3.connect(str(src_path))
    bconn = sqlite3.connect(str(bak_path))
    try:
        sconn.backup(bconn)
    finally:
        bconn.close()
        sconn.close()

    # Restore backup into fresh file and verify integrity + data
    bconn = sqlite3.connect(str(bak_path))
    rconn = sqlite3.connect(str(restored_path))
    try:
        bconn.backup(rconn)
        assert rconn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert rconn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        rconn.close()
        bconn.close()

    restored_db = StateDB(str(restored_path))
    docs = restored_db.list_documents(owner_id="usr_1")
    assert len(docs) == 1 and docs[0]["file_name"] == "Policy.pdf"


def test_gdrive_disconnect_removes_only_calling_users_token(tmp_path: Path):
    client, settings, _ = _prod_client(tmp_path)
    h_a, user_a = _register(client, "alice@example.com")
    h_b, user_b = _register(client, "bob@example.com")

    tok_a = Path(user_token_path(settings.google_oauth_token_file, user_a["user_id"]))
    tok_b = Path(user_token_path(settings.google_oauth_token_file, user_b["user_id"]))
    tok_a.parent.mkdir(parents=True, exist_ok=True)
    tok_a.write_text('{"token":"a"}', encoding="utf-8")
    tok_b.write_text('{"token":"b"}', encoding="utf-8")

    # Alice disconnects -> ONLY Alice's token is removed; Bob's token stays untouched
    assert client.post("/drive/disconnect", headers=h_a).status_code == 200
    assert not tok_a.exists()
    assert tok_b.exists()
