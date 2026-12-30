"""FastAPI application for RAG over Google Drive (Highwatch AI / Nimbus Retail)."""

from __future__ import annotations

import os

# Avoid macOS OpenMP (libomp) dual-runtime crashes when combining faiss-cpu + torch/tokenizers.
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import asyncio
import logging
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from backend.api.answerer import AnswerGenerator
from backend.api.schemas import (
    AskRequest,
    AskResponse,
    Citation,
    LoginRequest,
    RegisterRequest,
    SyncRequest,
)
from backend.app.auth import (
    AuthenticatedUser,
    generate_session_token,
    generate_user_id,
    hash_password,
    normalize_email,
    validate_password_strength,
    verify_password,
)
from backend.app.cache import QueryCache
from backend.app.config import Settings, get_settings
from backend.app.db import StateDB
from backend.app.pipeline import SyncPipeline, build_connector
from backend.app.rate_limit import SlidingWindowRateLimiter
from backend.connectors.gdrive import (
    GoogleAuthError,
    GoogleAuthRequiredError,
    GoogleDriveConnector,
    GoogleOAuthConfigError,
    OAuthStateStore,
    SCOPES,
    user_token_path,
    validate_drive_id,
)
from backend.embedding.embedder import build_embedder
from backend.search.hybrid import HybridRetriever
from backend.search.vector_store import FAISSStore

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


class AppContainer:
    """Holds initialized runtime services for dependency injection & testing."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = StateDB(settings.sqlite_db_path)
        if not settings.auth_required:
            repaired_chunks = self.db.align_chunks_with_document_owners()
            if repaired_chunks:
                logger.warning(
                    "Aligned %d stale chunk owner records in shared-workspace mode.",
                    repaired_chunks,
                )
        self.cache = QueryCache(
            enabled=settings.cache_enabled,
            ttl_seconds=settings.cache_ttl_seconds,
            max_size=settings.cache_max_size,
        )
        self.connector = build_connector(settings)
        self._gdrive_lock = threading.Lock()
        self._gdrive_connectors: dict[str, GoogleDriveConnector] = {}
        self.gdrive_connector = (
            self.connector
            if isinstance(self.connector, GoogleDriveConnector)
            else GoogleDriveConnector(
                service_account_file=settings.google_service_account_file,
                oauth_credentials_file=settings.google_oauth_credentials_file,
                oauth_token_file=settings.google_oauth_token_file,
                folder_id=settings.google_drive_folder_id,
                folder_name=settings.google_drive_folder_name,
            )
        )
        self._gdrive_connectors["default"] = self.gdrive_connector
        self.oauth_states = OAuthStateStore(
            ttl_seconds=settings.google_oauth_state_ttl_seconds,
            state_file=Path(settings.data_dir) / "oauth_states.json",
        )
        self.rate_limiter = SlidingWindowRateLimiter(enabled=settings.rate_limit_enabled)
        self.embedder = build_embedder(
            provider=settings.embedding_provider,
            model_name=settings.embedding_model,
            openai_api_key=settings.openai_api_key,
            dimension=settings.embedding_dimension,
        )
        self.vector_store = FAISSStore(
            index_path=settings.faiss_index_path,
            dimension=self.embedder.dimension,
        )
        self.retriever = HybridRetriever(
            embedder=self.embedder,
            vector_store=self.vector_store,
            rrf_k=settings.rrf_k,
            min_cosine_score=settings.min_cosine_score,
            min_term_coverage=settings.min_term_coverage,
            privileged_roles=settings.privileged_role_set,
        )
        self.pipeline = SyncPipeline(
            settings=settings,
            db=self.db,
            connector=self.connector,
            embedder=self.embedder,
            retriever=self.retriever,
            cache=self.cache,
        )
        self.answerer = AnswerGenerator(settings)
        self._bootstrap_admin_if_configured()
        self.pipeline.load_existing_index()

    def _bootstrap_admin_if_configured(self) -> None:
        email_raw = (self.settings.bootstrap_admin_email or "").strip()
        pwd_raw = self.settings.bootstrap_admin_password or ""
        if not email_raw or not pwd_raw:
            return
        try:
            email = normalize_email(email_raw)
            validate_password_strength(pwd_raw)
            existing = self.db.get_user_row_by_email(email)
            if existing is None:
                user = self.db.create_user(
                    user_id=generate_user_id(),
                    email=email,
                    display_name="Admin",
                    password_hash=hash_password(pwd_raw),
                    role="admin",
                )
                logger.info("Bootstrapped admin account.")
                owner_id = user.user_id
            else:
                if existing["role"] != "admin":
                    logger.warning(
                        "BOOTSTRAP_ADMIN_EMAIL matches an existing non-admin account; refusing implicit promotion."
                    )
                    return
                owner_id = existing["user_id"]
            if self.settings.bootstrap_claim_legacy_docs:
                claimed = self.db.claim_legacy_owner_records(owner_id)
                if claimed:
                    logger.info("Reassigned %d legacy document(s) to bootstrap admin.", claimed)
        except Exception:
            logger.warning("Bootstrap admin setup skipped due to invalid configuration.")

    def get_gdrive_connector(self, owner_id: str) -> GoogleDriveConnector:
        """Return an isolated GoogleDriveConnector bound strictly to owner_id's token file."""
        uid = (owner_id or "default").strip() or "default"
        with self._gdrive_lock:
            existing = self._gdrive_connectors.get(uid)
            if existing is not None:
                return existing
            token_file = user_token_path(self.settings.google_oauth_token_file, uid)
            conn = GoogleDriveConnector(
                service_account_file=self.settings.google_service_account_file if uid == "default" else "",
                oauth_credentials_file=self.settings.google_oauth_credentials_file,
                oauth_token_file=token_file,
                folder_id=self.settings.google_drive_folder_id if uid == "default" else "",
                folder_name=self.settings.google_drive_folder_name,
            )
            self._gdrive_connectors[uid] = conn
            return conn


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    container: dict[str, AppContainer] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        container["svc"] = AppContainer(cfg)
        yield

    app = FastAPI(
        title="Nimbus RAG over Google Drive",
        description=(
            "Incremental Google Drive ingestion, OCR & table-aware parsing, "
            "hybrid FAISS + BM25 retrieval, RBAC, prompt-injection defense, and grounded Q&A."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    allowed_origins = list(
        dict.fromkeys(
            [
                cfg.frontend_url.rstrip("/"),
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                "http://localhost:4173",
                "http://127.0.0.1:4173",
            ]
        )
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    def get_svc() -> AppContainer:
        if "svc" not in container:
            container["svc"] = AppContainer(cfg)
        return container["svc"]

    def _cookie_secure() -> bool:
        return bool(cfg.session_cookie_secure or cfg.frontend_url.lower().startswith("https://"))

    def _extract_session_token(request: Request) -> str | None:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            tok = auth_header[7:].strip()
            if tok:
                return tok
        cookie_tok = request.cookies.get(cfg.session_cookie_name)
        return cookie_tok.strip() if cookie_tok else None

    def _enforce_rate_limit(request: Request, bucket: str, limit: int, user_id: str | None = None) -> None:
        svc = get_svc()
        client_host = request.client.host if request.client else "unknown"
        ident = f"u:{user_id}" if user_id else f"ip:{client_host}"
        allowed, retry_after = svc.rate_limiter.check(f"{bucket}:{ident}", limit=limit)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please slow down and try again.",
                headers={"Retry-After": str(retry_after)},
            )

    def get_current_user(request: Request) -> AuthenticatedUser:
        svc = get_svc()
        token = _extract_session_token(request)
        if token:
            user = svc.db.get_session_user(token)
            if user is not None:
                return user
        if not cfg.auth_required:
            return AuthenticatedUser(
                user_id="default",
                email="local@nimbus.internal",
                display_name="Local Workspace",
                role="standard",
            )
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please sign in.",
        )

    @app.middleware("http")
    async def security_headers_and_limits(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error for %s %s", request.method, request.url.path)
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error."},
            )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/auth/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute)
        svc = get_svc()
        payload: dict[str, Any] = {
            "status": "ok",
            "auth_required": svc.settings.auth_required,
            "drive_mode": svc.settings.drive_mode,
            "vector_backend": svc.settings.vector_backend,
            "embedding_provider": svc.settings.embedding_provider,
            "embedding_model": svc.embedder.model_name,
            "llm_provider": svc.settings.llm_provider,
            "sync_version": svc.db.get_sync_version(),
        }
        # Only expose chunk counts and cache stats to authenticated callers (or legacy mode)
        token = _extract_session_token(request)
        user = svc.db.get_session_user(token) if token else None
        if not cfg.auth_required:
            payload["indexed_chunks"] = len(svc.retriever.chunks)
            payload["cache"] = svc.cache.stats()
        elif user is not None:
            payload["indexed_chunks"] = svc.db.count_chunks_for_owner(user.user_id)
            if user.role == "admin":
                payload["cache"] = svc.cache.stats()
        return payload

    # --- Local Session Authentication ---

    @app.post("/auth/register", status_code=201)
    async def auth_register(
        payload: RegisterRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "auth", cfg.rate_limit_auth_per_minute)
        svc = get_svc()
        if not svc.settings.allow_public_registration:
            raise HTTPException(status_code=403, detail="Public registration is disabled.")
        try:
            email = normalize_email(payload.email)
            password = validate_password_strength(payload.password)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        display_name = (payload.display_name or email.split("@")[0]).strip()[:100]
        try:
            # ALWAYS assign lowest-privilege "standard" role on self-registration
            user = svc.db.create_user(
                user_id=generate_user_id(),
                email=email,
                display_name=display_name,
                password_hash=hash_password(password),
                role="standard",
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists.",
            ) from exc

        raw_token = generate_session_token()
        expires_at = svc.db.create_session(raw_token, user.user_id, cfg.session_ttl_seconds)
        response.set_cookie(
            key=cfg.session_cookie_name,
            value=raw_token,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(),
            max_age=cfg.session_ttl_seconds,
            path="/",
        )
        return {
            "user": user.to_public_dict(),
            "token": raw_token,
            "expires_at": expires_at,
        }

    @app.post("/auth/login")
    async def auth_login(
        payload: LoginRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "auth", cfg.rate_limit_auth_per_minute)
        svc = get_svc()
        email = (payload.email or "").strip().lower()
        row = svc.db.get_user_row_by_email(email)
        # Constant-time rejection with generic message to prevent account enumeration
        if not row or not row["is_active"] or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(status_code=401, detail="Invalid email or password.")

        user = AuthenticatedUser(
            user_id=row["user_id"],
            email=row["email"],
            display_name=row["display_name"],
            role=row["role"],
            is_active=True,
        )
        raw_token = generate_session_token()
        expires_at = svc.db.create_session(raw_token, user.user_id, cfg.session_ttl_seconds)
        response.set_cookie(
            key=cfg.session_cookie_name,
            value=raw_token,
            httponly=True,
            samesite="lax",
            secure=_cookie_secure(),
            max_age=cfg.session_ttl_seconds,
            path="/",
        )
        return {
            "user": user.to_public_dict(),
            "token": raw_token,
            "expires_at": expires_at,
        }

    @app.post("/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        svc = get_svc()
        token = _extract_session_token(request)
        if token:
            svc.db.revoke_session(token)
        response.delete_cookie(key=cfg.session_cookie_name, path="/")
        return {"status": "logged_out"}

    @app.get("/auth/me")
    async def auth_me(request: Request) -> dict[str, Any]:
        svc = get_svc()
        token = _extract_session_token(request)
        user = svc.db.get_session_user(token) if token else None
        if user is not None:
            return {"authenticated": True, "auth_required": cfg.auth_required, "user": user.to_public_dict()}
        if not cfg.auth_required:
            return {
                "authenticated": True,
                "auth_required": False,
                "user": {
                    "user_id": "default",
                    "email": "local@nimbus.internal",
                    "display_name": "Local Workspace",
                    "role": "standard",
                },
            }
        raise HTTPException(status_code=401, detail="Authentication required. Please sign in.")

    @app.get("/auth/google/url")
    async def google_auth_url(
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "auth", cfg.rate_limit_auth_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        redirect_uri = svc.settings.google_oauth_redirect_uri
        connector = svc.get_gdrive_connector(current_user.user_id)
        temp_state = secrets.token_urlsafe(32)
        try:
            authorization_url, code_verifier = (
                connector.build_authorization_url_with_verifier(
                    redirect_uri=redirect_uri,
                    state=temp_state,
                )
            )
            emitted_state = parse_qs(urlparse(authorization_url).query).get("state", [temp_state])[0]
            svc.oauth_states.store(emitted_state, code_verifier, owner_id=current_user.user_id)
        except GoogleOAuthConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            logger.exception("Failed to build Google OAuth authorization URL")
            raise HTTPException(
                status_code=500, detail="Failed to generate Google OAuth authorization URL."
            )

        return {
            "authorization_url": authorization_url,
            "redirect_uri": redirect_uri,
            "scopes": SCOPES,
            "expires_in_seconds": svc.settings.google_oauth_state_ttl_seconds,
        }

    @app.get("/auth/google/callback")
    async def google_auth_callback(
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
    ) -> RedirectResponse:
        svc = get_svc()
        frontend_base = svc.settings.frontend_url.rstrip("/")

        def _redirect_error(msg: str) -> RedirectResponse:
            qs = urlencode({"drive_auth": "error", "message": msg})
            return RedirectResponse(url=f"{frontend_base}/?{qs}", status_code=302)

        if error:
            return _redirect_error(f"Google authorization denied or failed: {error}")

        is_valid_state, code_verifier, owner_id = (
            svc.oauth_states.consume_with_context(state) if state else (False, None, "default")
        )
        if not is_valid_state:
            return _redirect_error(
                "Invalid or expired OAuth state token. Please restart Google Drive connection."
            )

        if not code:
            return _redirect_error("Missing authorization code in Google OAuth callback.")

        connector = svc.get_gdrive_connector(owner_id)
        try:
            await asyncio.to_thread(
                connector.exchange_code_for_token,
                code,
                svc.settings.google_oauth_redirect_uri,
                code_verifier,
            )
        except GoogleAuthError as exc:
            return _redirect_error(str(exc))
        except Exception:
            logger.exception("Google OAuth token exchange failed")
            return _redirect_error("OAuth token exchange failed. Please try again.")

        qs = urlencode({"drive_auth": "success"})
        return RedirectResponse(url=f"{frontend_base}/?{qs}", status_code=302)

    @app.get("/drive/status")
    async def drive_status(
        request: Request,
        verify: bool = True,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        connector = svc.get_gdrive_connector(current_user.user_id)
        status = await asyncio.to_thread(connector.get_connection_status, verify)
        return {
            **status,
            "drive_mode": svc.settings.drive_mode,
            "redirect_uri": svc.settings.google_oauth_redirect_uri,
            "configured_folder_id": svc.settings.google_drive_folder_id or None,
            "configured_folder_name": svc.settings.google_drive_folder_name or None,
        }

    @app.post("/drive/disconnect")
    async def drive_disconnect(
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "auth", cfg.rate_limit_auth_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        connector = svc.get_gdrive_connector(current_user.user_id)
        return await asyncio.to_thread(connector.disconnect)

    @app.get("/drive/folders")
    async def drive_folders(
        request: Request,
        parent_id: str | None = Query(default=None, description="Optional parent Drive folder ID"),
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        if parent_id is not None and parent_id.strip():
            try:
                parent_id = validate_drive_id(parent_id, "parent_id")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            parent_id = None

        connector = svc.get_gdrive_connector(current_user.user_id)
        try:
            folders = await asyncio.to_thread(connector.list_folders, parent_id)
        except GoogleAuthRequiredError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except GoogleOAuthConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            logger.exception("Failed to list Google Drive folders")
            raise HTTPException(status_code=502, detail="Failed to list Google Drive folders.")

        return {"count": len(folders), "parent_id": parent_id, "folders": folders}

    @app.post("/sync-drive")
    async def sync_drive(
        request: Request,
        background_tasks: BackgroundTasks,
        sync_req: SyncRequest | None = None,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "sync", cfg.rate_limit_sync_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        req = sync_req or SyncRequest()

        folder_ids = None
        if req.folder_ids:
            try:
                folder_ids = [validate_drive_id(fid, "folder_id") for fid in req.folder_ids]
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        file_ids = None
        if req.file_ids:
            try:
                file_ids = [validate_drive_id(fid, "file_id") for fid in req.file_ids]
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        user_gdrive = svc.get_gdrive_connector(current_user.user_id)
        connector_override = None
        if req.source == "gdrive" or folder_ids or file_ids:
            connector_override = user_gdrive
        elif req.source == "local" and isinstance(svc.connector, GoogleDriveConnector):
            raise HTTPException(
                status_code=400,
                detail="Local mirror connector is not active (DRIVE_MODE=gdrive).",
            )
        elif isinstance(svc.connector, GoogleDriveConnector):
            connector_override = user_gdrive

        if req.run_in_background:
            def _bg_sync() -> None:
                try:
                    svc.pipeline.run_sync(
                        req.force_full,
                        folder_ids,
                        file_ids,
                        connector_override,
                        owner_id=current_user.user_id,
                    )
                except Exception as exc:
                    logger.exception("Background Drive sync failed: %s", exc)
                    now = datetime.now(timezone.utc).isoformat()
                    svc.db.record_sync_run(
                        started_at=now,
                        finished_at=now,
                        source=req.source,
                        sync_version=svc.db.get_sync_version(),
                        summary={
                            "status": "error",
                            "error": "Synchronization failed.",
                            "counts": {
                                "added": 0, "updated": 0, "renamed": 0, "deleted": 0,
                                "unchanged": 0, "duplicates": 0, "skipped": 0, "errors": 1,
                            },
                        },
                        owner_id=current_user.user_id,
                    )

            background_tasks.add_task(_bg_sync)
            return {
                "status": "accepted",
                "message": "Drive sync started in background. Poll GET /sync-status for progress.",
            }

        try:
            summary = await asyncio.to_thread(
                svc.pipeline.run_sync,
                req.force_full,
                folder_ids,
                file_ids,
                connector_override,
                current_user.user_id,
            )
            return summary
        except GoogleAuthRequiredError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except GoogleOAuthConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/sync-status")
    async def sync_status(
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        owner_filter = current_user.user_id if cfg.auth_required else None
        indexed_chunks = (
            svc.db.count_chunks_for_owner(current_user.user_id)
            if cfg.auth_required
            else len(svc.retriever.chunks)
        )
        return {
            "sync_version": svc.db.get_sync_version(),
            "indexed_chunks": indexed_chunks,
            "last_sync": svc.db.get_last_sync_run(owner_id=owner_filter),
            "cache": svc.cache.stats() if (not cfg.auth_required or current_user.role == "admin") else None,
        }

    @app.get("/documents")
    async def list_documents(
        request: Request,
        include_trashed: bool = False,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        owner_filter = current_user.user_id if cfg.auth_required else None
        docs = svc.db.list_documents(include_trashed=include_trashed, owner_id=owner_filter)
        return {"count": len(docs), "documents": docs}

    @app.delete("/documents/{doc_id}")
    async def delete_document(
        doc_id: str,
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        svc = get_svc()
        owner_filter = current_user.user_id if cfg.auth_required else None
        doc = svc.db.get_document(doc_id, owner_id=owner_filter)
        if not doc or doc["trashed"]:
            raise HTTPException(status_code=404, detail=f"Document '{doc_id}' not found.")

        def _remove() -> None:
            with svc.pipeline._sync_lock:
                svc.db.mark_document_trashed(doc_id, owner_id=owner_filter)
                svc.pipeline._promote_duplicate_if_needed(doc_id, owner_id=owner_filter)
                all_chunks = svc.db.load_all_chunks()
                svc.retriever.rebuild_index(
                    all_chunks, batch_size=svc.settings.embedding_batch_size
                )
                svc.db.bump_sync_version()
                svc.cache.clear()

        await asyncio.to_thread(_remove)
        return {"status": "deleted", "doc_id": doc_id, "file_name": doc["file_name"]}

    @app.post("/cache/clear")
    async def clear_cache(
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> dict[str, Any]:
        _enforce_rate_limit(request, "global", cfg.rate_limit_requests_per_minute, user_id=current_user.user_id)
        if cfg.auth_required and current_user.role != "admin":
            raise HTTPException(
                status_code=403,
                detail="Admin privileges are required to clear the shared query cache.",
            )
        svc = get_svc()
        cleared = svc.cache.clear()
        return {"status": "cleared", "entries_removed": cleared}

    @app.post("/ask", response_model=AskResponse)
    async def ask(
        ask_req: AskRequest,
        request: Request,
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AskResponse:
        _enforce_rate_limit(request, "ask", cfg.rate_limit_ask_per_minute, user_id=current_user.user_id)
        t0 = time.perf_counter()
        svc = get_svc()
        sync_version = svc.db.get_sync_version()
        top_k = ask_req.top_k or svc.settings.top_k

        # CRITICAL: When authentication is enabled, NEVER trust user_role from the client payload.
        effective_role = current_user.role if cfg.auth_required else (ask_req.user_role or current_user.role)
        owner_scope = current_user.user_id if cfg.auth_required else None

        cache_payload = {
            "owner_id": current_user.user_id,
            "query": ask_req.query.strip().lower(),
            "top_k": top_k,
            "filters": ask_req.filters or {},
            "include_archived": ask_req.include_archived,
            "user_role": (effective_role or "").strip().lower(),
        }
        cache_key = QueryCache.make_key(cache_payload, sync_version)

        if ask_req.use_cache:
            hit = svc.cache.get(cache_key)
            if hit is not None:
                latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                return AskResponse(**{**hit, "cached": True, "latency_ms": latency_ms})

        def _execute_rag() -> dict[str, Any]:
            results, warnings = svc.retriever.search(
                query=ask_req.query,
                top_k=top_k,
                filters=ask_req.filters,
                user_role=effective_role,
                include_archived=ask_req.include_archived,
                apply_relevance_gate=True,
                owner_id=owner_scope,
            )
            doc_chunks_map: dict[str, list[Any]] = {}
            for res in results:
                did = res.chunk.doc_id
                if did not in doc_chunks_map:
                    doc_chunks_map[did] = svc.db.get_chunks_for_doc(did, owner_id=owner_scope)

            ans_meta = svc.answerer.generate_with_metadata(
                ask_req.query,
                results,
                all_doc_chunks=doc_chunks_map,
            )

            retrieved_documents: list[str] = list(
                dict.fromkeys(res.chunk.file_name for res in results)
            )
            selected_chunk_set = set(ans_meta.selected_chunk_ids)
            cited_chunk_set = set(ans_meta.cited_chunk_ids)

            citations: list[dict[str, Any]] = []
            for res in results:
                c = res.chunk
                snippet = c.sanitized_text.splitlines()
                snippet_clean = " ".join(
                    line for line in snippet if not line.startswith("[Document:")
                )[:320]
                citations.append(
                    Citation(
                        doc_id=c.doc_id,
                        chunk_id=c.chunk_id,
                        chunk_index=c.chunk_index,
                        file_name=c.file_name,
                        folder_path=c.folder_path,
                        section=c.section,
                        page_number=c.page_number,
                        score=round(res.score, 5),
                        cosine_score=round(res.cosine_score, 4),
                        bm25_score=round(res.bm25_score, 4),
                        snippet=snippet_clean,
                        is_archived=c.is_archived,
                        access_level=c.access_level,
                        injection_detected=c.injection_detected,
                        selected_for_context=c.chunk_id in selected_chunk_set,
                        cited_in_answer=c.chunk_id in cited_chunk_set,
                    ).model_dump()
                )

            return {
                "answer": ans_meta.answer,
                "sources": ans_meta.cited_documents,
                "retrieved_documents": retrieved_documents,
                "selected_documents": ans_meta.selected_documents,
                "cited_documents": ans_meta.cited_documents,
                "citations": citations,
                "provider": ans_meta.provider,
                "cached": False,
                "sync_version": sync_version,
                "warnings": warnings,
            }

        payload = await asyncio.to_thread(_execute_rag)
        if ask_req.use_cache:
            svc.cache.set(cache_key, payload)

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return AskResponse(**{**payload, "latency_ms": latency_ms})

    return app


app = create_app()
