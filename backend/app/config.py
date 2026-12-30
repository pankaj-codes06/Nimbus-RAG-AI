"""Core configuration loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repo root relative to this module (backend/app/config.py -> project root)
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _resolve_from_root(path_value: str) -> str:
    if not path_value or not path_value.strip():
        return ""
    p = Path(path_value).expanduser()
    if p.is_absolute():
        return str(p)
    return str((PROJECT_ROOT / p).resolve())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # Drive connector
    drive_mode: Literal["gdrive", "local"] = "local"
    local_drive_path: str = "./nimbus_sample_data/drive_upload"
    local_drive_manifest: str = ""

    google_service_account_file: str = ""
    google_oauth_credentials_file: str = ""
    google_oauth_token_file: str = "./data/gdrive_token.json"
    google_oauth_redirect_uri: str = "http://127.0.0.1:8000/auth/google/callback"
    google_oauth_state_ttl_seconds: int = 600
    google_drive_folder_id: str = ""
    google_drive_folder_name: str = "Nimbus_RAG_Test"
    frontend_url: str = "http://localhost:5173"

    # Embedding
    embedding_provider: Literal["sentence_transformers", "openai", "hash_fallback"] = (
        "sentence_transformers"
    )
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_batch_size: int = 32
    embedding_dimension: int = 384

    # Storage / Search
    vector_backend: Literal["faiss", "opensearch"] = "faiss"
    data_dir: str = "./data"
    faiss_index_path: str = "./data/faiss.index"
    sqlite_db_path: str = "./data/nimbus_rag.db"
    raw_files_dir: str = "./data/raw_files"

    opensearch_host: str = "localhost"
    opensearch_port: int = 9200
    opensearch_index: str = "nimbus_rag_chunks"
    opensearch_use_ssl: bool = False
    opensearch_user: str = ""
    opensearch_password: str = ""

    # Processing & chunking
    chunk_size: int = 700
    chunk_overlap: int = 120
    ocr_enabled: bool = True
    ocr_dpi: int = 250

    # Retrieval & cache
    top_k: int = 5
    rrf_k: int = 60
    min_cosine_score: float = 0.25
    min_term_coverage: float = 0.34
    cache_enabled: bool = True
    cache_ttl_seconds: int = 300
    cache_max_size: int = 256

    # LLM / Answer layer
    llm_provider: Literal["auto", "openai", "gemini", "ollama", "extractive"] = "auto"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"

    # Access control / folder semantics
    restricted_folders: str = "Restricted"
    archive_folders: str = "Archive"
    privileged_roles: str = "hr_leadership,admin"

    # Production authentication & multi-user isolation
    auth_required: bool = True
    allow_public_registration: bool = True
    session_ttl_seconds: int = 86400  # 24 hours
    session_cookie_name: str = "nimbus_session"
    session_cookie_secure: bool = False  # Automatically True if frontend_url is https://
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    bootstrap_claim_legacy_docs: bool = False

    # API rate limiting & upload/download limits
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 120
    rate_limit_auth_per_minute: int = 15
    rate_limit_ask_per_minute: int = 30
    rate_limit_sync_per_minute: int = 10
    max_file_size_bytes: int = 25 * 1024 * 1024  # 25 MB

    @model_validator(mode="after")
    def _resolve_relative_paths(self) -> "Settings":
        self.local_drive_path = _resolve_from_root(self.local_drive_path)
        self.local_drive_manifest = _resolve_from_root(self.local_drive_manifest)
        self.google_service_account_file = _resolve_from_root(self.google_service_account_file)
        self.google_oauth_credentials_file = _resolve_from_root(self.google_oauth_credentials_file)
        self.google_oauth_token_file = _resolve_from_root(self.google_oauth_token_file)
        self.data_dir = _resolve_from_root(self.data_dir)
        self.faiss_index_path = _resolve_from_root(self.faiss_index_path)
        self.sqlite_db_path = _resolve_from_root(self.sqlite_db_path)
        self.raw_files_dir = _resolve_from_root(self.raw_files_dir)
        return self

    @property
    def restricted_folder_set(self) -> set[str]:
        return {f.strip().lower() for f in self.restricted_folders.split(",") if f.strip()}

    @property
    def archive_folder_set(self) -> set[str]:
        return {f.strip().lower() for f in self.archive_folders.split(",") if f.strip()}

    @property
    def privileged_role_set(self) -> set[str]:
        return {r.strip().lower() for r in self.privileged_roles.split(",") if r.strip()}

    def ensure_dirs(self) -> None:
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        Path(self.raw_files_dir).mkdir(parents=True, exist_ok=True)
        Path(self.sqlite_db_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.faiss_index_path).parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
