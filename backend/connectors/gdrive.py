"""Google Drive API v3 connector (Service Account + secure web-flow OAuth 2.0)."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.app.models import RemoteFile
from backend.connectors.base import (
    BaseConnector,
    DOCX_MIME,
    GOOGLE_DOC_MIME,
    GOOGLE_FOLDER_MIME,
)

logger = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

# Strict allow-list for Google Drive file/folder IDs to prevent query injection
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class GoogleAuthError(Exception):
    """Base error for Google OAuth / credential issues."""


class GoogleAuthRequiredError(GoogleAuthError):
    """Raised when user must connect or reconnect Google Drive via OAuth."""


class GoogleOAuthConfigError(GoogleAuthError):
    """Raised when OAuth client JSON is missing, invalid, or wrong client type."""


def validate_drive_id(value: str, label: str = "id") -> str:
    cleaned = (value or "").strip()
    if not DRIVE_ID_RE.match(cleaned):
        raise ValueError(f"Invalid Google Drive {label}: must match [A-Za-z0-9_-]{{1,128}}.")
    return cleaned


def _safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._() -]+", "_", name).strip() or "document"


def _escape_drive_query_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _write_secure_json(path: Path, content: str) -> None:
    """Atomically write sensitive token JSON with owner-only permissions (0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)


def _is_localhost_redirect(redirect_uri: str) -> bool:
    host = (urlparse(redirect_uri).hostname or "").lower()
    return host in {"127.0.0.1", "localhost"}


def user_token_path(base_token_file: str, user_id: str) -> str:
    """Return an isolated 0600-ready OAuth token file path per user_id.

    The legacy 'default' owner keeps base_token_file so existing single-user setups
    continue working seamlessly without losing authorization.
    """
    uid = (user_id or "default").strip()
    if uid == "default":
        return base_token_file
    base = Path(base_token_file)
    digest = hashlib.sha256(uid.encode("utf-8")).hexdigest()[:24]
    return str(base.parent / "tokens" / f"gdrive_{digest}.json")


class OAuthStateStore:
    """Thread-safe, single-use, TTL-expiring CSRF state + PKCE verifier + user_id store.

    Optionally persists to a 0600 JSON file so pending logins survive uvicorn --reload.
    """

    def __init__(self, ttl_seconds: int = 600, state_file: str | Path | None = None) -> None:
        self.ttl_seconds = ttl_seconds
        self.state_file = Path(state_file) if state_file else None
        self._lock = threading.RLock()
        # state -> (expires_at_wallclock, pkce_code_verifier, owner_id)
        self._states: dict[str, tuple[float, str | None, str]] = {}
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        if not self.state_file or not self.state_file.exists():
            return
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded: dict[str, tuple[float, str | None, str]] = {}
                for k, v in raw.items():
                    if isinstance(v, list) and len(v) == 3:
                        loaded[str(k)] = (float(v[0]), v[1], str(v[2] or "default"))
                    elif isinstance(v, list) and len(v) == 2:
                        loaded[str(k)] = (float(v[0]), v[1], "default")
                self._states = loaded
        except Exception:
            self._states = {}

    def _save_to_disk(self) -> None:
        if not self.state_file:
            return
        try:
            if not self._states:
                self.state_file.unlink(missing_ok=True)
                return
            payload = {
                k: [exp, verifier, owner_id]
                for k, (exp, verifier, owner_id) in self._states.items()
            }
            _write_secure_json(self.state_file, json.dumps(payload))
        except Exception as exc:
            logger.debug("Could not persist OAuth state file: %s", exc)

    def store(
        self, state: str, code_verifier: str | None = None, owner_id: str = "default"
    ) -> None:
        now = time.time()
        with self._lock:
            self._load_from_disk()
            self._prune(now)
            self._states[state] = (now + self.ttl_seconds, code_verifier, owner_id or "default")
            self._save_to_disk()

    def issue(self, code_verifier: str | None = None, owner_id: str = "default") -> str:
        state = secrets.token_urlsafe(32)
        self.store(state, code_verifier, owner_id=owner_id)
        return state

    def consume_with_context(self, candidate: str) -> tuple[bool, str | None, str]:
        """Validate & consume state in constant time, returning (is_valid, code_verifier, owner_id)."""
        if not candidate:
            return False, None, "default"
        now = time.time()
        with self._lock:
            self._load_from_disk()
            self._prune(now)
            matched_key: str | None = None
            for stored in self._states:
                if secrets.compare_digest(stored, candidate):
                    matched_key = stored
            if matched_key is None:
                self._save_to_disk()
                return False, None, "default"
            expires_at, code_verifier, owner_id = self._states.pop(matched_key)
            self._save_to_disk()
            if now > expires_at:
                return False, None, "default"
            return True, code_verifier, owner_id

    def consume_with_verifier(self, candidate: str) -> tuple[bool, str | None]:
        valid, verifier, _ = self.consume_with_context(candidate)
        return valid, verifier

    def consume(self, candidate: str) -> bool:
        valid, _, _ = self.consume_with_context(candidate)
        return valid

    def _prune(self, now: float) -> None:
        expired = [k for k, (exp, _v, _o) in self._states.items() if now > exp]
        for k in expired:
            del self._states[k]


def inspect_oauth_client_config(credentials_file: str) -> dict[str, Any]:
    """Inspect Google OAuth client secrets file WITHOUT exposing any secrets.

    Returns dict with keys: configured, exists, client_type ('web'|'installed'|'unknown'),
    redirect_uris, error.
    """
    if not credentials_file or not credentials_file.strip():
        return {
            "configured": False,
            "exists": False,
            "client_type": None,
            "redirect_uris": [],
            "error": (
                "GOOGLE_OAUTH_CREDENTIALS_FILE is not set. Download a Web application "
                "OAuth 2.0 client JSON from Google Cloud Console and set its path in .env."
            ),
        }

    path = Path(credentials_file).expanduser()
    if not path.exists():
        return {
            "configured": True,
            "exists": False,
            "client_type": None,
            "redirect_uris": [],
            "error": (
                "OAuth credentials file was not found at the path configured by "
                "GOOGLE_OAUTH_CREDENTIALS_FILE."
            ),
        }

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "configured": True,
            "exists": True,
            "client_type": "unknown",
            "redirect_uris": [],
            "error": "GOOGLE_OAUTH_CREDENTIALS_FILE does not contain valid JSON.",
        }

    if "web" in data and isinstance(data["web"], dict):
        return {
            "configured": True,
            "exists": True,
            "client_type": "web",
            "redirect_uris": list(data["web"].get("redirect_uris") or []),
            "error": None,
        }

    if "installed" in data and isinstance(data["installed"], dict):
        return {
            "configured": True,
            "exists": True,
            "client_type": "installed",
            "redirect_uris": list(data["installed"].get("redirect_uris") or []),
            "error": (
                "The configured credentials JSON is a Desktop-app ('installed') OAuth client. "
                "For the backend web redirect callback flow (/auth/google/callback), create a "
                "'Web application' OAuth 2.0 Client ID in Google Cloud Console and add the "
                "Authorized Redirect URI matching GOOGLE_OAUTH_REDIRECT_URI."
            ),
        }

    return {
        "configured": True,
        "exists": True,
        "client_type": "unknown",
        "redirect_uris": [],
        "error": (
            "Unrecognized OAuth credentials JSON format. Expected a Google Cloud "
            "'web' OAuth 2.0 client JSON file."
        ),
    }


class GoogleDriveConnector(BaseConnector):
    """Connects to Google Drive via Service Account or OAuth 2.0 and syncs folders/files."""

    source_name = "gdrive"

    def __init__(
        self,
        service_account_file: str = "",
        oauth_credentials_file: str = "",
        oauth_token_file: str = "./data/gdrive_token.json",
        folder_id: str = "",
        folder_name: str = "Nimbus_RAG_Test",
    ) -> None:
        self.service_account_file = service_account_file
        self.oauth_credentials_file = oauth_credentials_file
        self.oauth_token_file = oauth_token_file
        self.folder_id = folder_id
        self.folder_name = folder_name
        self._service: Any = None
        # Must be RLock: _get_service() holds _lock while _load_credentials() may refresh
        # an expired token and call invalidate_service().
        self._lock = threading.RLock()

    def invalidate_service(self) -> None:
        """Clear cached Drive API client so updated/refreshed tokens take effect."""
        with self._lock:
            self._service = None

    def disconnect(self) -> dict[str, Any]:
        """Remove stored OAuth token and clear cached Drive service (does not delete indexed docs)."""
        token_path = Path(self.oauth_token_file)
        removed = False
        if token_path.exists():
            token_path.unlink(missing_ok=True)
            removed = True
        self.invalidate_service()
        return {"status": "disconnected", "token_removed": removed, "connected": False}

    def _validate_web_oauth_config(self) -> Path:
        info = inspect_oauth_client_config(self.oauth_credentials_file)
        if info["client_type"] != "web":
            raise GoogleOAuthConfigError(info["error"] or "Invalid Google OAuth configuration.")
        return Path(self.oauth_credentials_file).expanduser()

    def build_authorization_url_with_verifier(
        self, redirect_uri: str, state: str
    ) -> tuple[str, str | None]:
        """Generate Google OAuth 2.0 consent URL + PKCE code_verifier (must be saved for callback)."""
        creds_path = self._validate_web_oauth_config()
        from google_auth_oauthlib.flow import Flow

        flow = Flow.from_client_secrets_file(
            str(creds_path),
            scopes=SCOPES,
            redirect_uri=redirect_uri,
        )
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            prompt="consent",
            state=state,
        )
        # google-auth-oauthlib >= 1.x auto-generates a PKCE code_verifier and sends
        # code_challenge=S256; callback MUST send the matching code_verifier or Google
        # rejects the exchange with "(invalid_grant) Missing code verifier".
        return auth_url, getattr(flow, "code_verifier", None)

    def build_authorization_url(self, redirect_uri: str, state: str) -> str:
        """Backward-compatible wrapper returning only the authorization URL."""
        auth_url, _ = self.build_authorization_url_with_verifier(redirect_uri, state)
        return auth_url

    def exchange_code_for_token(
        self,
        code: str,
        redirect_uri: str,
        code_verifier: str | None = None,
    ) -> dict[str, Any]:
        """Exchange authorization code (+ PKCE verifier) for tokens and save securely (0600)."""
        if not code or not code.strip():
            raise GoogleAuthError("Missing authorization code from Google callback.")
        creds_path = self._validate_web_oauth_config()
        from google_auth_oauthlib.flow import Flow

        prev_insecure = os.environ.get("OAUTHLIB_INSECURE_TRANSPORT")
        prev_relax = os.environ.get("OAUTHLIB_RELAX_TOKEN_SCOPE")
        # Allow http:// ONLY for loopback local development callbacks.
        if _is_localhost_redirect(redirect_uri):
            os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"
        os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = "1"
        try:
            flow = Flow.from_client_secrets_file(
                str(creds_path),
                scopes=SCOPES,
                redirect_uri=redirect_uri,
                autogenerate_code_verifier=False,
            )
            if code_verifier:
                flow.code_verifier = code_verifier
            flow.fetch_token(code=code)
            creds = flow.credentials
        finally:
            if _is_localhost_redirect(redirect_uri):
                if prev_insecure is None:
                    os.environ.pop("OAUTHLIB_INSECURE_TRANSPORT", None)
                else:
                    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = prev_insecure
            if prev_relax is None:
                os.environ.pop("OAUTHLIB_RELAX_TOKEN_SCOPE", None)
            else:
                os.environ["OAUTHLIB_RELAX_TOKEN_SCOPE"] = prev_relax

        token_path = Path(self.oauth_token_file)
        _write_secure_json(token_path, creds.to_json())
        self.invalidate_service()
        logger.info("Saved Google Drive OAuth token securely to %s", token_path)
        return self.get_connection_status(verify_remote=True)

    def _load_credentials(self) -> tuple[Any, str]:
        """Load valid credentials (refreshing expired OAuth tokens when possible).

        Never triggers interactive CLI login inside the web backend.
        Returns (credentials, auth_type).
        """
        if self.service_account_file:
            sa_path = Path(self.service_account_file).expanduser()
            if not sa_path.exists():
                raise GoogleOAuthConfigError(
                    "Configured GOOGLE_SERVICE_ACCOUNT_FILE was not found."
                )
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_file(
                str(sa_path), scopes=SCOPES
            )
            return creds, "service_account"

        token_path = Path(self.oauth_token_file)
        if not token_path.exists():
            raise GoogleAuthRequiredError(
                "Google Drive is not connected yet. Click 'Connect Google Drive' to authorize read-only access."
            )

        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        try:
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except Exception as exc:
            raise GoogleAuthRequiredError(
                f"Saved Google Drive token is unreadable ({exc}). Please reconnect Google Drive."
            ) from exc

        if not creds.valid:
            if creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                    _write_secure_json(token_path, creds.to_json())
                    self.invalidate_service()
                    logger.info("Refreshed expired Google Drive OAuth token.")
                except RefreshError as exc:
                    raise GoogleAuthRequiredError(
                        "Google Drive access token expired or was revoked. Please reconnect Google Drive."
                    ) from exc
            else:
                raise GoogleAuthRequiredError(
                    "Google Drive token expired and no refresh token is available. Please reconnect."
                )

        return creds, "oauth"

    def _get_service(self) -> Any:
        with self._lock:
            if self._service is not None:
                return self._service
            from googleapiclient.discovery import build

            creds, auth_type = self._load_credentials()
            self._service = build("drive", "v3", credentials=creds, cache_discovery=False)
            logger.info("Initialized Google Drive client (%s).", auth_type)
            return self._service

    def get_connection_status(self, verify_remote: bool = False) -> dict[str, Any]:
        """Return safe connection status (NEVER exposes tokens or client secrets)."""
        oauth_info = inspect_oauth_client_config(self.oauth_credentials_file)
        sa_configured = bool(self.service_account_file and Path(self.service_account_file).expanduser().exists())
        token_path = Path(self.oauth_token_file)
        token_present = token_path.exists()

        status: dict[str, Any] = {
            "connected": False,
            "auth_type": None,
            "account_email": None,
            "account_name": None,
            "credentials_configured": sa_configured or (oauth_info["exists"] and oauth_info["client_type"] == "web"),
            "client_type": "service_account" if sa_configured else oauth_info["client_type"],
            "token_present": token_present,
            "token_expired": None,
            "has_refresh_token": None,
            "scopes": SCOPES,
            "error": None,
        }

        if not sa_configured and oauth_info["error"]:
            status["error"] = oauth_info["error"]
            if not token_present:
                return status

        if not sa_configured and not token_present:
            return status

        try:
            creds, auth_type = self._load_credentials()
            status["auth_type"] = auth_type
            status["connected"] = True
            if auth_type == "oauth":
                status["token_expired"] = bool(creds.expired)
                status["has_refresh_token"] = bool(creds.refresh_token)
            if verify_remote:
                from googleapiclient.discovery import build

                service = build("drive", "v3", credentials=creds, cache_discovery=False)
                about = service.about().get(fields="user(displayName,emailAddress)").execute()
                user = about.get("user") or {}
                status["account_name"] = user.get("displayName")
                status["account_email"] = user.get("emailAddress")
        except GoogleAuthError as exc:
            status["connected"] = False
            status["error"] = str(exc)
        except Exception as exc:
            status["connected"] = False
            status["error"] = f"Failed to verify Google Drive connection: {exc}"

        return status

    def list_folders(
        self,
        parent_id: str | None = None,
        page_size: int = 50,
    ) -> list[dict[str, Any]]:
        """List accessible Google Drive folders (optionally scoped to a parent folder ID)."""
        service = self._get_service()
        clauses = [f"mimeType = '{GOOGLE_FOLDER_MIME}'", "trashed = false"]
        if parent_id:
            safe_parent = validate_drive_id(parent_id, label="parent_id")
            clauses.append(f"'{safe_parent}' in parents")

        folders: list[dict[str, Any]] = []
        page_token: str | None = None
        while len(folders) < 200:
            res = (
                service.files()
                .list(
                    q=" and ".join(clauses),
                    fields="nextPageToken, files(id, name, parents, modifiedTime)",
                    orderBy="name",
                    pageSize=min(page_size, 100),
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            for f in res.get("files", []):
                folders.append(
                    {
                        "id": f["id"],
                        "name": f.get("name", "Untitled"),
                        "parents": f.get("parents") or [],
                        "modified_time": f.get("modifiedTime", ""),
                    }
                )
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        return folders

    def _resolve_root_folder_id(self, service: Any) -> str:
        if self.folder_id:
            return validate_drive_id(self.folder_id, label="folder_id")
        escaped_name = _escape_drive_query_literal(self.folder_name)
        query = (
            f"mimeType = '{GOOGLE_FOLDER_MIME}' "
            f"and name = '{escaped_name}' "
            "and trashed = false"
        )
        res = (
            service.files()
            .list(
                q=query,
                fields="files(id, name)",
                pageSize=10,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        files = res.get("files", [])
        if not files:
            raise FileNotFoundError(
                f"Google Drive folder '{self.folder_name}' not found."
            )
        self.folder_id = files[0]["id"]
        logger.info("Resolved Drive folder '%s' -> %s", self.folder_name, self.folder_id)
        return self.folder_id

    def list_files(
        self,
        folder_ids: list[str] | None = None,
        file_ids: list[str] | None = None,
    ) -> list[RemoteFile]:
        """List files recursively under selected folder_ids, specific file_ids, or configured root."""
        service = self._get_service()
        discovered: list[RemoteFile] = []
        seen_doc_ids: set[str] = set()

        if folder_ids:
            for raw_fid in folder_ids:
                fid = validate_drive_id(raw_fid, label="folder_id")
                meta = (
                    service.files()
                    .get(fileId=fid, fields="id, name, mimeType, trashed", supportsAllDrives=True)
                    .execute()
                )
                if meta.get("trashed"):
                    continue
                if meta.get("mimeType") != GOOGLE_FOLDER_MIME:
                    raise ValueError(f"Drive ID '{fid}' is not a folder.")
                self._walk_folder(service, fid, meta.get("name", ""), discovered, seen_doc_ids)
        elif not file_ids:
            root_id = self._resolve_root_folder_id(service)
            self._walk_folder(service, root_id, "", discovered, seen_doc_ids)

        if file_ids:
            for raw_id in file_ids:
                fid = validate_drive_id(raw_id, label="file_id")
                if fid in seen_doc_ids:
                    continue
                f = (
                    service.files()
                    .get(
                        fileId=fid,
                        fields="id, name, mimeType, modifiedTime, md5Checksum, headRevisionId, size, trashed",
                        supportsAllDrives=True,
                    )
                    .execute()
                )
                if f.get("trashed"):
                    continue
                mime = f.get("mimeType", "")
                if mime == GOOGLE_FOLDER_MIME:
                    self._walk_folder(service, fid, f.get("name", ""), discovered, seen_doc_ids)
                    continue
                discovered.append(self._to_remote_file(f, ""))
                seen_doc_ids.add(fid)

        return discovered

    def _to_remote_file(self, f: dict[str, Any], folder_path: str) -> RemoteFile:
        mime = f.get("mimeType", "")
        is_gdoc = mime == GOOGLE_DOC_MIME
        checksum = (
            f.get("md5Checksum")
            or f"{f.get('headRevisionId', '')}:{f.get('modifiedTime', '')}"
        )
        return RemoteFile(
            doc_id=f["id"],
            file_name=f.get("name", "untitled"),
            mime_type=mime,
            folder_path=folder_path,
            source=self.source_name,
            modified_time=f.get("modifiedTime", ""),
            checksum=checksum,
            size_bytes=int(f.get("size") or 0),
            is_google_doc=is_gdoc,
            trashed=bool(f.get("trashed", False)),
        )

    def _walk_folder(
        self,
        service: Any,
        folder_id: str,
        current_path: str,
        out: list[RemoteFile],
        seen_doc_ids: set[str],
    ) -> None:
        safe_id = validate_drive_id(folder_id, label="folder_id")
        page_token: str | None = None
        while True:
            res = (
                service.files()
                .list(
                    q=f"'{safe_id}' in parents and trashed = false",
                    fields=(
                        "nextPageToken, "
                        "files(id, name, mimeType, modifiedTime, md5Checksum, "
                        "headRevisionId, size, trashed)"
                    ),
                    pageSize=100,
                    pageToken=page_token,
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                )
                .execute()
            )
            for f in res.get("files", []):
                mime = f.get("mimeType", "")
                name = f.get("name", "untitled")
                if mime == GOOGLE_FOLDER_MIME:
                    sub_path = f"{current_path}/{name}".strip("/")
                    self._walk_folder(service, f["id"], sub_path, out, seen_doc_ids)
                    continue
                if f["id"] in seen_doc_ids:
                    continue
                seen_doc_ids.add(f["id"])
                out.append(self._to_remote_file(f, current_path))
            page_token = res.get("nextPageToken")
            if not page_token:
                break

    def download_file(self, remote_file: RemoteFile, dest_dir: Path) -> Path:
        from googleapiclient.http import MediaIoBaseDownload

        safe_doc_id = validate_drive_id(remote_file.doc_id, label="doc_id")
        service = self._get_service()
        dest_dir.mkdir(parents=True, exist_ok=True)

        safe_name = _safe_filename(remote_file.file_name)
        if remote_file.is_google_doc:
            # Export Google Docs as DOCX to preserve tables and heading structure
            request = service.files().export_media(
                fileId=safe_doc_id,
                mimeType=DOCX_MIME,
            )
            if not safe_name.lower().endswith(".docx"):
                safe_name = f"{safe_name}.docx"
        else:
            request = service.files().get_media(fileId=safe_doc_id)

        dest_path = dest_dir / f"{safe_doc_id}__{safe_name}"
        tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
        buf = io.FileIO(tmp_path, "wb")
        try:
            downloader = MediaIoBaseDownload(buf, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()
        except Exception:
            buf.close()
            tmp_path.unlink(missing_ok=True)
            raise
        else:
            buf.close()
            os.replace(tmp_path, dest_path)
        return dest_path
