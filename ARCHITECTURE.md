# Nimbus RAG AI — Architecture Reference

This document details how the implemented codebase processes documents, executes hybrid retrieval, handles Google Drive OAuth 2.0, enforces optional authentication and isolation, and stores state in SQLite + FAISS.

---

## 1. End-to-End Ingestion & Incremental Sync

Implemented across `backend/connectors/`, `backend/processing/`, `backend/embedding/`, and `backend/app/pipeline.py`.

```mermaid
flowchart TD
    A["POST /sync-drive\n(full or selective folder_ids / file_ids)"] --> B["Connector.list_files()"]
    B --> C{"MIME supported?\n(PDF, DOCX, TXT, Google Doc)"}
    C -- No --> S1["Record skipped_unsupported\n(wrapped in PermissionError guard)"]
    C -- Yes --> D{"Unchanged checksum\n& same name/folder?"}
    D -- Yes --> U["Skip (unchanged)"]
    D -- "Same checksum,\nnew name/folder" --> R["update_document_rename()\nin SQLite (in-place)"]
    D -- "New / modified" --> DL["download_file()\n(atomic .part write, 25 MB cap)"]
    DL --> P["parse_document()\n(PyMuPDF tables / Tesseract OCR / DOCX / TXT encoding)"]
    P --> CH["chunk_document()\n(section breadcrumbs, table headers, injection quarantine)"]
    CH --> DEDUP["Owner-scoped SHA-256 dedup\n(prefer non-Archive / non-'Copy of')"]
    DEDUP --> DBW["Upsert document & replace_chunks()\n(checks owner_id on conflict)"]
    DBW --> SW{"Full root sync?\n(no folder_ids / file_ids)"}
    SW -- Yes --> DEL["Trash missing docs for owner\n& promote duplicate if present"]
    SW -- No --> REB
    DEL --> REB["Rebuild FAISS IndexFlatIP + BM25Okapi\n(only if index_dirty or force_full)"]
    REB --> CACHE["bump_sync_version() & cache.clear()"]
```

**Key reliability details:**
- Selective syncs (`folder_ids` or `file_ids`) **never** run the deletion sweep, so documents outside the selected scope are preserved.
- Per-file `DocumentParseError`, `PermissionError` (cross-owner `doc_id` conflict), and unexpected errors are recorded individually in `sync_runs` with sanitized messages (absolute server paths stripped by `_sanitize_error_reason()`), so one failing file does not abort healthy files.
- `FAISSStore.save()` writes `.tmp` files and commits via `os.replace()`. On startup, `load_existing_index()` verifies both file readability and exact chunk-ID sequence parity with SQLite; if missing, corrupted, or stale, it rebuilds automatically from SQLite.

---

## 2. Hybrid Retrieval & Grounded Answer Flow

Implemented in `backend/search/` (`bm25.py`, `query_intent.py`, `hybrid.py`, `vector_store.py`) and `backend/api/answerer.py`.

```mermaid
sequenceDiagram
    participant C as Client / ChatPage
    participant API as POST /ask (main.py)
    participant QC as QueryCache
    participant HR as HybridRetriever
    participant DB as StateDB (SQLite)
    participant AG as AnswerGenerator

    C->>API: AskRequest (query, top_k, filters, include_archived, use_cache)
    API->>API: Resolve owner_scope & effective_role (ignore client user_role if AUTH_REQUIRED=true)
    API->>QC: Check cache key (sync_version, owner_id, query, filters, role)
    alt Cache hit
        QC-->>API: Cached payload (cached=true)
    else Cache miss
        API->>HR: search(query, top_k, filters, role, owner_id)
        HR->>HR: Filter allowed_indices (owner_id, RBAC, archive, meta/README exclusion)
        HR->>HR: FAISS dense search (expanded pool when owner-scoped)
        HR->>HR: BM25Okapi sparse search over allowed_indices
        HR->>HR: RRF fusion + coverage boost + security SOP boost + relevance gating
        HR-->>API: Ranked SearchResult[] + injection warnings
        API->>DB: Load sibling chunks for comparison/summarization
        API->>AG: generate_with_metadata(query, results, all_doc_chunks)
        AG->>AG: Extractive formatter OR OpenAI/Gemini/Ollama (+ External Knowledge fallback)
        AG->>AG: _sanitize_generated_citations() against retrieved chunks
        AG-->>API: AnswerMetadata (answer, selected/cited provenance)
        API->>QC: Store response
    end
    API-->>C: AskResponse
```

**Implemented answer formatting & fallback rules:**
- **Extractive mode** (default when `LLM_PROVIDER=auto` and no `OPENAI_API_KEY`/`GEMINI_API_KEY` is configured):
  - Outputs **Direct Answer** → **Detailed Explanation** → **Sources** (with exact `[file_name, p. X, chunk Y]`).
  - Leave queries naming an employment type (`intern`, `contract`, `full-time`, `part-time`) match and lead with that exact table row.
  - Broad policy queries sort metadata-only lines (`Policy code`, `Version`, `Effective`, `Document ID`, `Owner`, `Last updated`) after substantive policy rules.
  - Soft-wrapped PDF prose lines are reflowed before sentence splitting and boilerplate filtering so fragments are not returned.
  - Duplicate filenames across folders (e.g., `sync_changes/Refund_Policy.pdf` vs `drive_upload/Policies/Refund_Policy.pdf`) are disambiguated with `folder_path/file_name` in comparisons and **Sources**.
  - Does **not** call external knowledge when no relevant document chunks match; returns `I could not find information about that in the available documents.`
- **Configured LLM mode** (`openai`, `gemini`, or `ollama`):
  - When no document evidence is retrieved, calls `EXTERNAL_ONLY_SYSTEM_PROMPT` and labels the answer **External Knowledge** with no citations or sources.
  - For mixed answers, document-backed claims carry verified chunk citations while unsupported details are separated under **External Knowledge**. Any generated citation not matching a retrieved `(file_name, page_number, chunk_index)` chunk is stripped.

---

## 3. Google Drive OAuth 2.0 + PKCE Flow

Implemented in `backend/connectors/gdrive.py` and `backend/api/main.py`.

```mermaid
sequenceDiagram
    participant U as User Browser
    participant API as FastAPI Backend
    participant ST as OAuthStateStore (data/oauth_states.json, 0600)
    participant G as Google OAuth / Drive v3

    U->>API: GET /auth/google/url
    API->>API: Build consent URL + PKCE code_verifier (Web client JSON)
    API->>ST: Persist state -> [expires_at, code_verifier, owner_id]
    API-->>U: authorization_url
    U->>G: User grants drive.readonly consent
    G-->>API: GET /auth/google/callback?code=...&state=...
    API->>ST: Single-use constant-time consume_with_context(state)
    API->>G: Exchange code + code_verifier for access/refresh tokens
    API->>API: Atomically save token (0600) to user_token_path(owner_id)
    API-->>U: 302 redirect to FRONTEND_URL/?drive_auth=success
```

- Legacy `owner_id='default'` uses `GOOGLE_OAUTH_TOKEN_FILE` (`./data/gdrive_token.json`).
- Authenticated users (`owner_id != 'default'`) use isolated token files under `data/tokens/gdrive_<sha256_prefix>.json` (`0600`).
- Expired access tokens refresh automatically using `refresh_token` under a re-entrant lock (`threading.RLock()`).
- `POST /drive/disconnect` removes only the calling user's token file and leaves indexed documents intact.

---

## 4. SQLite Database Schema

Defined in `backend/app/db.py` (WAL mode, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`).

| Table | Primary Key | Key Columns | Status |
| :--- | :--- | :--- | :--- |
| `meta` | `key` | `key`, `value` (`sync_version`) | Active |
| `documents` | `doc_id` | `owner_id`, `file_name`, `folder_path`, `mime_type`, `source`, `checksum`, `content_hash`, `status`, `status_reason`, `access_level`, `is_archived`, `is_duplicate`, `duplicate_of_doc_id`, `used_ocr`, `injection_detected`, `chunk_count`, `version`, `trashed`, `last_synced_at` | Active |
| `chunks` | `chunk_id` | `doc_id` (FK → `documents`), `owner_id`, `file_name`, `folder_path`, `text`, `sanitized_text`, `page_number`, `chunk_index`, `section`, `access_level`, `is_archived`, `is_table`, `injection_detected`, `injection_matches`, `metadata_json` | Active |
| `sync_runs` | `run_id` | `owner_id`, `started_at`, `finished_at`, `source`, `sync_version`, `summary_json` | Active |
| `users` | `user_id` | `email` (UNIQUE), `display_name`, `password_hash` (`scrypt`), `role`, `is_active`, `created_at` | Active when `AUTH_REQUIRED=true` |
| `sessions` | `token_hash` | `user_id` (FK → `users`), `created_at`, `expires_at`, `revoked_at` | Active when `AUTH_REQUIRED=true` |
| `conversations` | `conversation_id` | `owner_id`, `title`, `created_at`, `updated_at` | Schema reserved (UI uses session state) |
| `messages` | `message_id` | `conversation_id` (FK → `conversations`), `owner_id`, `role`, `content`, `sources_json`, `citations_json`, `created_at` | Schema reserved (UI uses session state) |

**Indexes:** `idx_chunks_doc_id`, `idx_documents_hash`, `idx_documents_status`, `idx_documents_owner`, `idx_chunks_owner`, `idx_sync_runs_owner`, `idx_sessions_user`, `idx_conversations_owner`, `idx_messages_conv`.

**Ownership invariant:** `count_chunks_for_owner()` and `load_all_chunks()` join `chunks` and `documents` with `AND c.owner_id = d.owner_id`, preventing mismatched chunk rows from inflating counts or leaking across users.

---

## 5. Authentication & Security Model

- **`AUTH_REQUIRED=false` (local `.env` / `.env.example`):** Login is disabled; requests operate as the local workspace user (`user_id="default"`).
- **`AUTH_REQUIRED=true` (code default & `.env.production.example`):**
  - Every protected endpoint validates an opaque session token (SHA-256 hashed in `sessions`) from `Authorization: Bearer <token>` or the `HttpOnly; SameSite=Lax` cookie (`nimbus_session`).
  - `POST /auth/register` always assigns `role="standard"`.
  - `BOOTSTRAP_ADMIN_EMAIL` creates an `admin` account only if the email does not already exist; it refuses to implicitly promote an existing non-admin account.
  - `POST /ask` strictly uses `current_user.role` from SQLite and ignores client-supplied `user_role`.
  - `POST /cache/clear` requires `role="admin"` (`403` otherwise).
  - `GET /health` omits global chunk counts and cache stats for unauthenticated callers.
- **Security headers & limits:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Cache-Control: no-store` on `/auth/*`, explicit-origin CORS (no wildcard with credentials), sliding-window rate limits (`429` + `Retry-After`), and sanitized `500` responses.

---

## 6. Key API Schemas (`backend/api/schemas.py`)

- **`SyncRequest`**: `force_full`, `run_in_background`, `folder_ids` (max 50), `file_ids` (max 100), `source` (`auto` | `gdrive` | `local`).
- **`AskRequest`**: `query` (1–2000 chars), `top_k` (1–20), `filters` (`doc_id`, `file_name`, `folder_path`, `source`, `mime_type`, `access_level`, `is_archived`, `is_table`), `include_archived`, `user_role` (ignored when `AUTH_REQUIRED=true`), `use_cache`.
- **`AskResponse`**: `answer`, `sources` (cited doc names), `retrieved_documents`, `selected_documents`, `cited_documents`, `citations` (`Citation[]` with `selected_for_context` and `cited_in_answer`), `provider`, `cached`, `sync_version`, `latency_ms`, `warnings`.
