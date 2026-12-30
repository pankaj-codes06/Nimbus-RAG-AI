"""Production security tests: auth, sessions, multi-user isolation, RBAC, rate limits, Drive token isolation, migrations."""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.auth import hash_password, verify_password
from backend.app.config import Settings
from backend.app.db import StateDB
from backend.app.models import RemoteFile
from backend.connectors.gdrive import GoogleDriveConnector, OAuthStateStore, user_token_path

ROOT = Path(__file__).resolve().parent.parent


def _make_prod_app(tmp_path: Path, **overrides):
    d = tmp_path / "data"
    drive_dir = tmp_path / "drive"
    drive_dir.mkdir(parents=True, exist_ok=True)
    defaults = dict(
        drive_mode="local",
        local_drive_path=str(drive_dir),
        embedding_provider="hash_fallback",
        llm_provider="extractive",
        auth_required=True,
        allow_public_registration=True,
        session_ttl_seconds=3600,
        rate_limit_enabled=True,
        rate_limit_requests_per_minute=200,
        rate_limit_auth_per_minute=30,
        rate_limit_ask_per_minute=30,
        rate_limit_sync_per_minute=20,
        data_dir=str(d),
        faiss_index_path=str(d / "faiss.index"),
        sqlite_db_path=str(d / "nimbus.db"),
        raw_files_dir=str(d / "raw"),
        google_oauth_token_file=str(d / "gdrive_token.json"),
    )
    defaults.update(overrides)
    settings = Settings(**defaults)
    app = create_app(settings)
    return app, settings, drive_dir


def _register_and_headers(client: TestClient, email: str, password: str = "StrongPass123!"):
    r = client.post(
        "/auth/register",
        json={"email": email, "password": password, "display_name": email.split("@")[0]},
    )
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["user"]["role"] == "standard"
    token = data["token"]
    return {"Authorization": f"Bearer {token}"}, data["user"], token


def test_password_hashing_uses_scrypt_and_constant_time_verify():
    h1 = hash_password("MySecretP@ss1")
    h2 = hash_password("MySecretP@ss1")
    assert h1.startswith("scrypt$")
    assert h1 != h2  # unique random salt per hash
    assert verify_password("MySecretP@ss1", h1) is True
    assert verify_password("WrongPassword", h1) is False


def test_unauthenticated_requests_rejected_and_security_headers_present(tmp_path: Path):
    app, _, _ = _make_prod_app(tmp_path)
    client = TestClient(app)

    # /health remains public for uptime checks and carries security headers
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["auth_required"] is True
    assert h.headers.get("x-content-type-options") == "nosniff"
    assert h.headers.get("x-frame-options") == "DENY"

    # Every protected endpoint must fail closed with 401
    for method, path, kwargs in [
        ("GET", "/auth/me", {}),
        ("GET", "/documents", {}),
        ("GET", "/sync-status", {}),
        ("GET", "/drive/status", {}),
        ("GET", "/drive/folders", {}),
        ("GET", "/auth/google/url", {}),
        ("POST", "/drive/disconnect", {}),
        ("POST", "/sync-drive", {"json": {}}),
        ("POST", "/ask", {"json": {"query": "hello"}}),
        ("POST", "/cache/clear", {}),
        ("DELETE", "/documents/any_id", {}),
    ]:
        res = client.request(method, path, **kwargs)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"


def test_login_logout_and_expired_session(tmp_path: Path):
    app, settings, _ = _make_prod_app(tmp_path, session_ttl_seconds=1)
    client = TestClient(app)

    headers, user, token = _register_and_headers(client, "alice@example.com")
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "alice@example.com"
    assert me.headers.get("cache-control") == "no-store"

    # Bad password rejected
    bad = client.post("/auth/login", json={"email": "alice@example.com", "password": "wrong"})
    assert bad.status_code == 401

    # Logout revokes session server-side immediately
    out = client.post("/auth/logout", headers=headers)
    assert out.status_code == 200
    assert client.get("/auth/me", headers=headers).status_code == 401

    # Re-login and verify session expiry
    login = client.post("/auth/login", json={"email": "alice@example.com", "password": "StrongPass123!"})
    assert login.status_code == 200
    new_headers = {"Authorization": f"Bearer {login.json()['token']}"}
    assert client.get("/auth/me", headers=new_headers).status_code == 200
    time.sleep(1.15)
    assert client.get("/auth/me", headers=new_headers).status_code == 401


def test_client_supplied_user_role_never_trusted(tmp_path: Path):
    app, settings, drive_dir = _make_prod_app(tmp_path)
    restricted_dir = drive_dir / "Restricted"
    restricted_dir.mkdir(parents=True)
    (restricted_dir / "Leadership_Compensation.txt").write_text(
        "CEO annual salary is INR 1,20,00,000.", encoding="utf-8"
    )
    client = TestClient(app)

    headers, user, _ = _register_and_headers(client, "standard@example.com")
    assert user["role"] == "standard"

    sync = client.post("/sync-drive", headers=headers, json={})
    assert sync.status_code == 200

    # Attacker tries to spoof user_role="hr_leadership" in POST /ask payload
    resp = client.post(
        "/ask",
        headers=headers,
        json={"query": "What is the CEO salary?", "user_role": "hr_leadership"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "1,20,00,000" not in body["answer"]
    assert "Leadership_Compensation.txt" not in body["sources"]


def test_cross_user_document_retrieval_cache_and_delete_isolation(tmp_path: Path):
    app, settings, drive_dir = _make_prod_app(tmp_path)
    client = TestClient(app)

    h_alice, alice, _ = _register_and_headers(client, "alice@example.com")
    h_bob, bob, _ = _register_and_headers(client, "bob@example.com")

    # Alice syncs her secret project doc
    (drive_dir / "Alice_Secret.txt").write_text(
        "Project Falcon launch code is FALCON-ALPHA-9942.", encoding="utf-8"
    )
    assert client.post("/sync-drive", headers=h_alice, json={}).status_code == 200

    alice_docs = client.get("/documents", headers=h_alice).json()["documents"]
    assert len(alice_docs) == 1
    alice_doc_id = alice_docs[0]["doc_id"]

    # Bob sees ZERO of Alice's documents
    bob_docs = client.get("/documents", headers=h_bob).json()["documents"]
    assert bob_docs == []

    # Alice queries & populates cache
    a_ask = client.post("/ask", headers=h_alice, json={"query": "What is the Project Falcon launch code?"}).json()
    assert "FALCON-ALPHA-9942" in a_ask["answer"]
    assert a_ask["sources"] == ["Alice_Secret.txt"]

    # Bob queries the EXACT same question -> MUST NOT get Alice's chunks or cached answer!
    b_ask = client.post("/ask", headers=h_bob, json={"query": "What is the Project Falcon launch code?"}).json()
    assert "FALCON-ALPHA-9942" not in b_ask["answer"]
    assert b_ask["sources"] == []
    assert b_ask["cached"] is False

    # Bob tries to delete Alice's document -> 404 and Alice's doc stays intact
    del_attempt = client.delete(f"/documents/{alice_doc_id}", headers=h_bob)
    assert del_attempt.status_code == 404
    assert len(client.get("/documents", headers=h_alice).json()["documents"]) == 1

    # Alice CAN delete her own document
    ok_del = client.delete(f"/documents/{alice_doc_id}", headers=h_alice)
    assert ok_del.status_code == 200
    assert client.get("/documents", headers=h_alice).json()["documents"] == []


def test_rate_limiting_returns_429_with_retry_after(tmp_path: Path):
    app, _, _ = _make_prod_app(tmp_path, rate_limit_auth_per_minute=2)
    client = TestClient(app)

    client.post("/auth/login", json={"email": "x@example.com", "password": "bad"})
    client.post("/auth/login", json={"email": "x@example.com", "password": "bad"})
    r3 = client.post("/auth/login", json={"email": "x@example.com", "password": "bad"})
    assert r3.status_code == 429
    assert int(r3.headers.get("retry-after", "0")) >= 1


def test_per_user_gdrive_token_isolation_and_state_binding(tmp_path: Path):
    base_tok = str(tmp_path / "data" / "gdrive_token.json")
    p_default = user_token_path(base_tok, "default")
    p_alice = user_token_path(base_tok, "usr_alice")
    p_bob = user_token_path(base_tok, "usr_bob")
    assert p_default == base_tok
    assert p_alice != p_bob
    assert p_alice != base_tok
    assert "tokens" in p_alice

    state_store = OAuthStateStore(ttl_seconds=60, state_file=tmp_path / "states.json")
    st_alice = state_store.issue(code_verifier="ver-a", owner_id="usr_alice")
    ok, ver, owner = state_store.consume_with_context(st_alice)
    assert ok is True and ver == "ver-a" and owner == "usr_alice"


def test_file_size_limit_enforced_during_sync(tmp_path: Path):
    app, _, drive_dir = _make_prod_app(tmp_path, max_file_size_bytes=50)
    (drive_dir / "Too_Big.txt").write_text("X" * 200, encoding="utf-8")
    client = TestClient(app)
    headers, _, _ = _register_and_headers(client, "size@example.com")
    res = client.post("/sync-drive", headers=headers, json={}).json()
    assert res["counts"]["errors"] == 1
    assert "maximum allowed size" in res["errors"][0]["reason"].lower()


def test_legacy_db_safe_migration_preserves_existing_rows(tmp_path: Path):
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE documents (
            doc_id TEXT PRIMARY KEY,
            file_name TEXT NOT NULL,
            folder_path TEXT NOT NULL DEFAULT '',
            mime_type TEXT NOT NULL,
            source TEXT NOT NULL,
            modified_time TEXT NOT NULL DEFAULT '',
            checksum TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL DEFAULT '',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            status_reason TEXT NOT NULL DEFAULT '',
            access_level TEXT NOT NULL DEFAULT 'public',
            is_archived INTEGER NOT NULL DEFAULT 0,
            is_duplicate INTEGER NOT NULL DEFAULT 0,
            duplicate_of_doc_id TEXT,
            used_ocr INTEGER NOT NULL DEFAULT 0,
            injection_detected INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            local_path TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            trashed INTEGER NOT NULL DEFAULT 0,
            last_synced_at TEXT NOT NULL
        );
        INSERT INTO documents (doc_id, file_name, mime_type, source, status, last_synced_at)
        VALUES ('leg_1', 'Old_Doc.pdf', 'application/pdf', 'gdrive', 'indexed', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    # Running StateDB init must add owner_id safely without deleting Old_Doc.pdf
    db = StateDB(str(db_path))
    docs = db.list_documents()
    assert len(docs) == 1
    assert docs[0]["doc_id"] == "leg_1"
    assert docs[0]["owner_id"] == "default"
