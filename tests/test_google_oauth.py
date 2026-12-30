"""Tests for Google Drive web-flow OAuth 2.0, CSRF state, folder listing, and RAG sync."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.app.config import Settings
from backend.app.models import RemoteFile
from backend.connectors.gdrive import (
    OAuthStateStore,
    SCOPES,
    inspect_oauth_client_config,
    validate_drive_id,
)

FAKE_WEB_CLIENT = {
    "web": {
        "client_id": "1234567890-test.apps.googleusercontent.com",
        "project_id": "nimbus-test",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_secret": "GOCSPX-TEST-SECRET-NEVER-EXPOSE",
        "redirect_uris": ["http://127.0.0.1:8000/auth/google/callback"],
    }
}

FAKE_INSTALLED_CLIENT = {
    "installed": {
        "client_id": "1234567890-desktop.apps.googleusercontent.com",
        "client_secret": "GOCSPX-DESKTOP-SECRET",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }
}


def _make_app(tmp_path: Path, creds_file: str = "", token_file: Path | None = None):
    data_dir = tmp_path / "data"
    tok = token_file or (data_dir / "gdrive_token.json")
    settings = Settings(
        drive_mode="gdrive",
        google_oauth_credentials_file=creds_file,
        google_oauth_token_file=str(tok),
        google_oauth_redirect_uri="http://127.0.0.1:8000/auth/google/callback",
        frontend_url="http://localhost:5173",
        embedding_provider="hash_fallback",
        llm_provider="extractive",
        data_dir=str(data_dir),
        faiss_index_path=str(data_dir / "faiss.index"),
        sqlite_db_path=str(data_dir / "nimbus.db"),
        raw_files_dir=str(data_dir / "raw_files"),
        auth_required=False,
    )
    app = create_app(settings)
    return TestClient(app), tok


def test_validate_drive_id_rejects_injection():
    assert validate_drive_id("1AbCdEf_123-xyz") == "1AbCdEf_123-xyz"
    with pytest.raises(ValueError):
        validate_drive_id("' or '1'='1")
    with pytest.raises(ValueError):
        validate_drive_id("../secret")


def test_oauth_state_store_single_use(tmp_path: Path):
    state_file = tmp_path / "oauth_states.json"
    store1 = OAuthStateStore(ttl_seconds=60, state_file=state_file)
    state = store1.issue(code_verifier="pkce-verifier-1234567890")
    assert state_file.exists()
    assert stat.S_IMODE(os.stat(state_file).st_mode) == 0o600

    # Simulate server reload / new process reading persisted state file
    store2 = OAuthStateStore(ttl_seconds=60, state_file=state_file)
    assert store2.consume("wrong-state") is False
    valid, verifier = store2.consume_with_verifier(state)
    assert valid is True
    assert verifier == "pkce-verifier-1234567890"
    # Replay must fail and state file is cleaned up
    assert store2.consume(state) is False
    assert not state_file.exists()


def test_disconnect_removes_token(tmp_path: Path):
    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, token_path = _make_app(tmp_path, creds_file=str(creds_path))
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps({"token": "old", "scopes": SCOPES}), encoding="utf-8")

    res = client.post("/drive/disconnect")
    assert res.status_code == 200
    assert res.json() == {"status": "disconnected", "token_removed": True, "connected": False}
    assert not token_path.exists()


def test_missing_credentials_returns_clear_error(tmp_path: Path):
    client, _ = _make_app(tmp_path, creds_file="")
    res = client.get("/auth/google/url")
    assert res.status_code == 400
    assert "GOOGLE_OAUTH_CREDENTIALS_FILE" in res.json()["detail"]

    st = client.get("/drive/status?verify=false")
    assert st.status_code == 200
    body = st.json()
    assert body["connected"] is False
    assert body["credentials_configured"] is False

    folders = client.get("/drive/folders")
    assert folders.status_code == 401


def test_desktop_installed_credentials_rejected_with_guidance(tmp_path: Path):
    creds_path = tmp_path / "credentials_installed.json"
    creds_path.write_text(json.dumps(FAKE_INSTALLED_CLIENT), encoding="utf-8")

    info = inspect_oauth_client_config(str(creds_path))
    assert info["client_type"] == "installed"
    assert "Web application" in info["error"]

    client, _ = _make_app(tmp_path, creds_file=str(creds_path))
    res = client.get("/auth/google/url")
    assert res.status_code == 400
    assert "Desktop-app" in res.json()["detail"]
    assert "GOCSPX-DESKTOP-SECRET" not in res.text


def test_web_oauth_url_callback_token_storage_and_csrf(tmp_path: Path):
    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, token_path = _make_app(tmp_path, creds_file=str(creds_path))

    # 1. Generate authorization URL
    url_res = client.get("/auth/google/url")
    assert url_res.status_code == 200
    data = url_res.json()
    auth_url = data["authorization_url"]
    assert "accounts.google.com" in auth_url
    assert "GOCSPX-TEST-SECRET" not in url_res.text

    parsed_qs = parse_qs(urlparse(auth_url).query)
    assert SCOPES[0] in parsed_qs["scope"][0]
    assert parsed_qs["access_type"] == ["offline"]
    assert parsed_qs["redirect_uri"] == ["http://127.0.0.1:8000/auth/google/callback"]
    state = parsed_qs["state"][0]

    # 2. Invalid CSRF state rejected
    bad = client.get("/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert bad.status_code == 302
    assert "drive_auth=error" in bad.headers["location"]
    assert "Invalid+or+expired+OAuth+state" in bad.headers["location"]

    # 3. Google error param handled cleanly
    denied = client.get("/auth/google/callback?error=access_denied", follow_redirects=False)
    assert denied.status_code == 302
    assert "access_denied" in denied.headers["location"]

    # 4. Valid callback exchanges token WITH matching PKCE code_verifier and saves with 0600 permissions
    fake_token_json = json.dumps(
        {
            "token": "ya29.fake-access-token",
            "refresh_token": "1//fake-refresh-token",
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": FAKE_WEB_CLIENT["web"]["client_id"],
            "client_secret": FAKE_WEB_CLIENT["web"]["client_secret"],
            "scopes": SCOPES,
        }
    )
    mock_flow = MagicMock()
    mock_flow.credentials.to_json.return_value = fake_token_json

    # Confirm the URL actually included PKCE code_challenge=S256
    assert parsed_qs.get("code_challenge_method") == ["S256"]
    assert bool(parsed_qs.get("code_challenge"))

    with patch("google_auth_oauthlib.flow.Flow.from_client_secrets_file", return_value=mock_flow), \
         patch("backend.connectors.gdrive.GoogleDriveConnector.get_connection_status", return_value={"connected": True}):
        ok = client.get(f"/auth/google/callback?code=valid-code&state={state}", follow_redirects=False)

    assert ok.status_code == 302
    assert ok.headers["location"] == "http://localhost:5173/?drive_auth=success"
    # Verify PKCE code_verifier was propagated to the callback Flow instance
    assert isinstance(mock_flow.code_verifier, str) and len(mock_flow.code_verifier) >= 43
    assert token_path.exists()
    # Owner-only permissions (0600)
    assert stat.S_IMODE(os.stat(token_path).st_mode) == 0o600
    assert "ya29.fake-access-token" not in ok.headers["location"]

    # 5. Replay attack with reused state rejected
    replay = client.get(f"/auth/google/callback?code=valid-code&state={state}", follow_redirects=False)
    assert replay.status_code == 302
    assert "drive_auth=error" in replay.headers["location"]


def test_expired_token_auto_refreshes_and_persists_0600(tmp_path: Path):
    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, token_path = _make_app(tmp_path, creds_file=str(creds_path))
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps({"token": "old", "refresh_token": "r1", "scopes": SCOPES}), encoding="utf-8")

    mock_creds = MagicMock()
    mock_creds.valid = False
    mock_creds.expired = True
    mock_creds.refresh_token = "r1"
    refreshed_json = json.dumps(
        {
            "token": "ya29.refreshed",
            "refresh_token": "r1",
            "scopes": SCOPES,
        }
    )
    mock_creds.to_json.return_value = refreshed_json

    mock_service = MagicMock()
    mock_service.about().get().execute.return_value = {
        "user": {"displayName": "Refreshed User", "emailAddress": "refreshed@example.com"}
    }

    with patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=mock_creds), \
         patch("googleapiclient.discovery.build", return_value=mock_service):
        res = client.get("/drive/status?verify=true")

    assert res.status_code == 200
    mock_creds.refresh.assert_called_once()
    assert res.json()["connected"] is True
    assert res.json()["account_email"] == "refreshed@example.com"
    assert "ya29.refreshed" not in res.text
    assert stat.S_IMODE(os.stat(token_path).st_mode) == 0o600
    assert json.loads(token_path.read_text(encoding="utf-8"))["token"] == "ya29.refreshed"


def test_drive_status_never_exposes_secrets(tmp_path: Path):
    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, token_path = _make_app(tmp_path, creds_file=str(creds_path))
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(
        json.dumps(
            {
                "token": "ya29.super-secret-access",
                "refresh_token": "1//super-secret-refresh",
                "token_uri": "https://oauth2.googleapis.com/token",
                "client_id": FAKE_WEB_CLIENT["web"]["client_id"],
                "client_secret": FAKE_WEB_CLIENT["web"]["client_secret"],
                "scopes": SCOPES,
            }
        ),
        encoding="utf-8",
    )

    mock_creds = MagicMock()
    mock_creds.valid = True
    mock_creds.expired = False
    mock_creds.refresh_token = "1//super-secret-refresh"

    mock_service = MagicMock()
    mock_service.about().get().execute.return_value = {
        "user": {"displayName": "Test User", "emailAddress": "test@example.com"}
    }
    with patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=mock_creds), \
         patch("googleapiclient.discovery.build", return_value=mock_service):
        res = client.get("/drive/status?verify=true")

    assert res.status_code == 200
    text = res.text
    assert "super-secret-access" not in text
    assert "super-secret-refresh" not in text
    assert "GOCSPX-TEST-SECRET" not in text
    body = res.json()
    assert body["connected"] is True
    assert body["account_email"] == "test@example.com"


def test_expired_token_refresh_failure_returns_401(tmp_path: Path):
    from google.auth.exceptions import RefreshError

    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, token_path = _make_app(tmp_path, creds_file=str(creds_path))
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(
        json.dumps(
            {
                "token": "expired",
                "refresh_token": "revoked",
                "token_uri": "https://oauth2.googleapis.com/token",
                "client_id": FAKE_WEB_CLIENT["web"]["client_id"],
                "client_secret": FAKE_WEB_CLIENT["web"]["client_secret"],
                "scopes": SCOPES,
            }
        ),
        encoding="utf-8",
    )

    mock_creds = MagicMock()
    mock_creds.valid = False
    mock_creds.expired = True
    mock_creds.refresh_token = "revoked"
    mock_creds.refresh.side_effect = RefreshError("invalid_grant")

    with patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=mock_creds):
        res = client.get("/drive/folders")
    assert res.status_code == 401
    assert "reconnect" in res.json()["detail"].lower()


def test_folders_validation_and_selected_folder_rag_sync(tmp_path: Path):
    creds_path = tmp_path / "credentials_web.json"
    creds_path.write_text(json.dumps(FAKE_WEB_CLIENT), encoding="utf-8")
    client, _ = _make_app(tmp_path, creds_file=str(creds_path))

    # Invalid folder ID rejected
    bad_parent = client.get("/drive/folders?parent_id='or'1'='1")
    assert bad_parent.status_code == 400

    bad_sync = client.post("/sync-drive", json={"folder_ids": ["bad/id!"]})
    assert bad_sync.status_code == 400

    # Mock remote Drive folder listing + file sync into real Hybrid RAG pipeline
    fake_file_path = tmp_path / "Remote_Policy.txt"
    fake_file_path.write_text(
        "Nimbus Remote Drive Test Policy\nEquipment stipend is INR 40,000 per year.",
        encoding="utf-8",
    )
    remote = RemoteFile(
        doc_id="drive_doc_001",
        file_name="Remote_Policy.txt",
        mime_type="text/plain",
        folder_path="HR",
        source="gdrive",
        modified_time="2026-12-29T00:00:00Z",
        checksum="abc123",
        size_bytes=fake_file_path.stat().st_size,
    )

    with patch("backend.connectors.gdrive.GoogleDriveConnector.list_folders", return_value=[{"id": "folder_hr_1", "name": "HR", "parents": [], "modified_time": "2026-12-29T00:00:00Z"}]), \
         patch("backend.connectors.gdrive.GoogleDriveConnector.list_files", return_value=[remote]), \
         patch("backend.connectors.gdrive.GoogleDriveConnector.download_file", return_value=fake_file_path):
        folders_res = client.get("/drive/folders")
        assert folders_res.status_code == 200
        assert folders_res.json()["folders"][0]["id"] == "folder_hr_1"

        sync_res = client.post("/sync-drive", json={"folder_ids": ["folder_hr_1"]})
        assert sync_res.status_code == 200
        assert sync_res.json()["counts"]["added"] == 1

    # Query synced Drive document through existing FAISS + BM25 + RRF pipeline
    ask_res = client.post("/ask", json={"query": "What is the equipment stipend?"})
    assert ask_res.status_code == 200
    body = ask_res.json()
    assert "40,000" in body["answer"]
    assert "Remote_Policy.txt" in body["sources"]
