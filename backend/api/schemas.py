"""FastAPI Pydantic request/response schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=100)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class SyncRequest(BaseModel):
    force_full: bool = Field(
        default=False,
        description="Re-parse and re-embed all files instead of only changed files.",
    )
    run_in_background: bool = Field(
        default=False,
        description="If true, schedule the sync asynchronously and return immediately.",
    )
    folder_ids: list[str] | None = Field(
        default=None,
        max_length=50,
        description="Optional list of Google Drive folder IDs to sync selectively.",
    )
    file_ids: list[str] | None = Field(
        default=None,
        max_length=100,
        description="Optional list of Google Drive file IDs to sync selectively.",
    )
    source: Literal["auto", "gdrive", "local"] = Field(
        default="auto",
        description="Connector source ('auto' uses DRIVE_MODE; 'gdrive' uses live Google Drive).",
    )


class AskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000, description="User question to answer over Drive docs.")
    top_k: int | None = Field(default=None, ge=1, le=20)
    filters: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Optional metadata filters: doc_id, file_name, folder_path, source, "
            "mime_type, access_level, is_archived, is_table."
        ),
    )
    include_archived: bool = Field(
        default=False,
        description="Include documents from Archive/ folders (excluded by default).",
    )
    user_role: str | None = Field(
        default=None,
        description="Caller role for RBAC (e.g. 'hr_leadership' unlocks Restricted/ docs).",
    )
    use_cache: bool = Field(default=True)


class Citation(BaseModel):
    doc_id: str
    chunk_id: str = ""
    chunk_index: int = 0
    file_name: str
    folder_path: str
    section: str
    page_number: int
    score: float
    cosine_score: float
    bm25_score: float
    snippet: str
    is_archived: bool = False
    access_level: str = "public"
    injection_detected: bool = False
    selected_for_context: bool = True
    cited_in_answer: bool = False


class AskResponse(BaseModel):
    answer: str
    sources: list[str]
    retrieved_documents: list[str] = Field(default_factory=list)
    selected_documents: list[str] = Field(default_factory=list)
    cited_documents: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    provider: str = "extractive"
    cached: bool = False
    sync_version: int = 0
    latency_ms: float = 0.0
    warnings: list[str] = Field(default_factory=list)
