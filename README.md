# Nimbus RAG AI

A full-stack **Retrieval-Augmented Generation (RAG)** knowledge assistant over **Google Drive** (and local mirror folders), built with **FastAPI**, **SQLite**, **FAISS**, **BM25 + Reciprocal Rank Fusion (RRF)**, **Sentence Transformers**, and a **React + Vite (JavaScript/JSX)** interface.

> **Current local mode:** Login is **disabled** in `.env` and `.env.example` (`AUTH_REQUIRED=false`), so the app opens directly to **AI Chat**. Optional session-based authentication and multi-user isolation are implemented and can be enabled with `AUTH_REQUIRED=true`. No LLM API key is set in the default local config, so `LLM_PROVIDER=auto` runs the **`extractive`** answer provider.

---

## Project Demo

Walk through Nimbus RAG AI end-to-end — document ingestion, Google Drive sync, hybrid retrieval, and grounded Q&A with chunk-level citations:

> **[▶ Watch Project Demo](https://drive.google.com/file/d/1i7UEYUtaF9MIaexZ5h3lM0M6U8v4AclV/view?usp=sharing)**

*Opens the demo video in Google Drive.*

---

## Features

### Implemented
- **Google Drive & local mirror ingestion** (`backend/connectors/`)
  - Live Google Drive API v3 via **Web-flow OAuth 2.0** (with CSRF `state` + PKCE `code_verifier`, auto-refresh, disconnect, nested folder traversal, selective folder sync) or **Service Account**.
  - Local mirror mode (`DRIVE_MODE=local`) supporting `.drive_manifest.json` for offline incremental sync testing.
  - Native Google Docs exported as `.docx` to preserve heading and table structure.
- **Document extraction & chunking** (`backend/processing/`)
  - **PDF**: PyMuPDF (`pymupdf`) with `find_tables()` row/header preservation across multi-page tables.
  - **Scanned PDFs (OCR)**: Automatic **Tesseract** fallback when a page lacks embedded text.
  - **DOCX**: Body-order paragraph and table traversal.
  - **TXT / MD**: Encoding detection (`utf-8-sig` → `charset-normalizer` → `latin-1`).
  - Graceful handling of empty, encrypted, corrupt, and unsupported files; repeated header/footer removal; SHA-256 exact deduplication; section-aware chunking with table-header repetition; and prompt-injection line quarantine.
- **Hybrid retrieval & RRF** (`backend/embedding/`, `backend/search/`)
  - Dense embeddings with **Sentence Transformers** (`all-MiniLM-L6-v2`, 384-dim) and **FAISS** (`IndexFlatIP`), plus optional OpenAI embeddings and `hash_fallback` for air-gapped tests.
  - Pure-Python **BM25Okapi** with morphological matching (`lose`/`lost`/`loss`, `steal`/`stolen`, etc.).
  - **Reciprocal Rank Fusion (RRF)** with query-intent detection (comparison, summarization, cross-document, historical/archived, security), meta/README example-query exclusion, document diversification, and calibrated relevance gating.
- **Grounded answer generation & citations** (`backend/api/answerer.py`)
  - Structured response order: **Direct Answer** → pointwise **Detailed Explanation** → optional **External Knowledge** (LLM only) → **Sources**.
  - Prefers the exact matching employment-type row (`intern`, `contract`, `full-time`, `part-time`) for leave questions, and prioritizes substantive policy rules ahead of metadata-only lines (`Policy code`, `Version`, `Effective`, etc.) on broad policy questions.
  - Sanitizes generated citations so only retrieved `(file_name, page_number, chunk_index)` chunks can be cited.
  - Supports **OpenAI**, **Gemini**, **Ollama**, and deterministic **extractive** mode. **External-knowledge fallback** is implemented for configured LLM providers only (disabled in `extractive` mode).
- **Optional authentication, RBAC & API hardening** (`backend/app/auth.py`, `rate_limit.py`, `main.py`)
  - `scrypt` password hashing, SHA-256-hashed opaque sessions (`HttpOnly`, `SameSite=Lax`, optional `Secure` cookie + `Bearer` token), session expiry, and logout revocation.
  - Per-user `owner_id` scoping across documents, chunks, sync runs, cache keys, and Drive tokens (`data/tokens/`).
  - Folder-based RBAC (`Restricted/` vs `privileged_roles`), archive exclusion (`Archive/`), sliding-window rate limiting (`429` + `Retry-After`), 25 MB file-size limit, path-traversal sanitization, scoped CORS, security headers, and sanitized `500` responses.
- **React + Vite web UI** (`frontend/`)
  - Light and Dark themes persisted in `localStorage` (`nimbus-theme`).
  - **AI Chat** (default view with filters, suggestions, inline formatting, collapsible citations, retry, and clear chat), **Overview** (index metrics, Google Drive OAuth connect/disconnect, folder selection, foreground/background sync, sanitized per-file errors), **Documents** (search, folder/status filters, trashed toggle, inspect modal, delete confirmation), **Settings** (theme, pipeline info, cache clear, API target), and optional **LoginPage** when `AUTH_REQUIRED=true`.

### Planned / Not Yet Implemented
- Persistent server-side chat history UI (`conversations` and `messages` SQLite tables exist in schema, but the frontend currently keeps chat history in React state for the current session).
- Password reset, email verification, and MFA/2FA for local authentication.
- Distributed rate limiting (Redis) and horizontal multi-worker scaling (PostgreSQL + pgvector/OpenSearch).
- Live OpenSearch retrieval integration inside `HybridRetriever` (an `OpenSearchStore` adapter exists in `backend/search/vector_store.py`, while `FAISSStore` is the active runtime store).

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Frontend\n(AI Chat, Overview, Documents, Settings, Optional Login)"] --> API["FastAPI Backend\n(REST API, RBAC, Rate Limits, Optional Auth)"]
    API --> CONN["Connectors\n(Google Drive OAuth 2.0 / Service Account / Local Mirror)"]
    CONN --> PROC["Processing Pipeline\n(PDF/OCR/Tables, DOCX, TXT, Chunker, Injection Defense)"]
    PROC --> EMB["Sentence Transformers\n(all-MiniLM-L6-v2)"]
    EMB --> RET["Hybrid Retriever\n(FAISS IndexFlatIP + BM25Okapi + RRF)"]
    PROC --> DB[("SQLite WAL DB\n(documents, chunks, sync_runs, users, sessions)")]
    RET --> ANS["Answer Layer\n(Extractive / OpenAI / Gemini / Ollama)"]
    DB --> ANS
    ANS --> API
```

For detailed sequence diagrams (OAuth + PKCE flow, hybrid retrieval, SQLite schema, and API payload schemas), see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend API** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2, Pydantic Settings, HTTPX |
| **RAG & Embeddings** | Sentence Transformers (`all-MiniLM-L6-v2`), FAISS (`faiss-cpu`), NumPy, pure-Python BM25Okapi, RRF |
| **Document Processing** | PyMuPDF (`pymupdf`), `python-docx`, `charset-normalizer`, Pillow, Tesseract OCR (`pytesseract` / `tesseract` binary) |
| **Storage & Cache** | SQLite (WAL mode, foreign keys), persisted FAISS index + ID manifest, thread-safe in-memory LRU/TTL cache |
| **Integrations** | Google Drive API v3 (`google-api-python-client`, `google-auth`, `google-auth-oauthlib`); optional OpenAI, Gemini, Ollama |
| **Frontend** | React 18, Vite 6, JavaScript / JSX (no TypeScript), CSS3, Lucide React |
| **Testing** | Pytest (54 tests), custom 22-case IR & faithfulness evaluation harness (`scripts/eval_rag.py`) |

---

## Folder Structure

```text
├── backend/
│   ├── api/
│   │   ├── answerer.py        # Grounded extractive & LLM answerer, citation verifier
│   │   ├── main.py            # FastAPI routes, middleware, CORS, optional auth & rate limits
│   │   └── schemas.py         # Pydantic request/response models
│   ├── app/
│   │   ├── auth.py            # scrypt password hashing & opaque session helpers
│   │   ├── cache.py           # Sync-version-invalidated LRU/TTL query cache
│   │   ├── config.py          # Environment-driven Pydantic Settings
│   │   ├── db.py              # SQLite WAL state store & idempotent migrations
│   │   ├── models.py          # Shared dataclasses (RemoteFile, DocumentChunk, SearchResult)
│   │   ├── pipeline.py        # Incremental sync, dedup, size limit, index orchestration
│   │   └── rate_limit.py      # Sliding-window in-memory rate limiter
│   ├── connectors/
│   │   ├── base.py            # BaseConnector interface & supported MIME types
│   │   ├── gdrive.py          # Google Drive API v3 (OAuth 2.0 + PKCE, Service Account)
│   │   └── local.py           # Local mirror connector (.drive_manifest.json support)
│   ├── embedding/
│   │   └── embedder.py        # SentenceTransformers, OpenAI, and hash fallback embedders
│   ├── processing/
│   │   ├── chunker.py         # Section- & table-aware chunker
│   │   ├── cleaner.py         # Unicode normalization & header/footer stripping
│   │   ├── parser.py          # PDF/OCR/DOCX/TXT extraction with graceful errors
│   │   └── security.py        # RBAC/archive tagging & prompt-injection quarantine
│   └── search/
│       ├── bm25.py            # Pure-Python BM25Okapi with morphological matching
│       ├── hybrid.py          # RRF fusion, owner/RBAC/meta filtering & relevance gating
│       ├── query_intent.py    # Intent, security topic, archive & meta-doc detection
│       └── vector_store.py    # Persistent FAISSStore + optional OpenSearchStore adapter
├── frontend/
│   ├── public/nimbus-mark.svg
│   ├── src/
│   │   ├── components/        # chat/, common/, documents/, layout/
│   │   ├── context/           # AuthContext.jsx, ThemeContext.jsx
│   │   ├── hooks/             # useNimbusData.js, useToasts.js
│   │   ├── pages/             # ChatPage, OverviewPage, DocumentsPage, SettingsPage, LoginPage
│   │   ├── services/api.js    # Centralized fetch client (/api proxy, timeout, error handling)
│   │   ├── styles/            # global.css, layout.css, components.css
│   │   └── utils/formatters.js
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.js         # Proxies /api -> VITE_API_BASE_URL (default 127.0.0.1:8000)
├── nimbus_sample_data/        # Sample corpus & sync_changes fixtures
├── scripts/
│   ├── eval_rag.py            # 22-case retrieval & faithfulness evaluation script
│   └── run_nimbus_eval.py     # End-to-end sample + incremental sync script -> SAMPLE_QUERIES.md
├── tests/                     # 54 pytest tests + eval_dataset.json
├── .env.example               # Local development env template (AUTH_REQUIRED=false)
├── .env.production.example    # Production env template (AUTH_REQUIRED=true)
├── ARCHITECTURE.md            # Technical architecture, schema & sequence diagrams
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── requirements.txt
└── SAMPLE_QUERIES.md
```

---

## Screenshots

No screenshots are committed to this repository yet. After running the app locally, you can capture and add images for:
1. **AI Chat** — structured answer with **Direct Answer**, **Detailed Explanation**, **Sources**, and expanded citation cards.
2. **Overview & Google Drive Sync** — summary strip, Drive connection status, folder picker, and sync results.
3. **Documents** — searchable table with status badges, metadata tags (`OCR`, `restricted`, `injection`), inspect modal, and delete confirmation.
4. **Settings** — Light/Dark theme toggle, active provider metadata, cache controls, and API target.

---

## Installation & Quick Start

### Prerequisites
- Python **3.11+**
- Node.js **18+** and `npm`
- **Tesseract OCR** (optional, required for scanned PDFs):
  - macOS: `brew install tesseract`
  - Ubuntu/Debian: `sudo apt install tesseract-ocr`

### 1. Backend Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --reload
```

### 2. Frontend Setup

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api/*` to `http://127.0.0.1:8000` by default, so no `frontend/.env` file is required locally. To call a backend directly without a proxy, copy `frontend/.env.example` to `frontend/.env` and set `VITE_USE_PROXY=false` and `VITE_API_BASE_URL=<backend-url>`.

### 3. Docker (Backend API)

```bash
docker compose up --build
```

The container serves the FastAPI backend on port `8000` and mounts persistent storage at `/app/data`. Use `docker compose --profile opensearch up --build` only if experimenting with the optional OpenSearch container.

---

## Usage

### Local Mirror Sync (no Google Drive credentials needed)
With `DRIVE_MODE=local` in `.env`, the backend indexes `nimbus_sample_data/drive_upload`:

```bash
# Sync documents
curl -X POST http://127.0.0.1:8000/sync-drive

# Ask a question
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "How many earned leaves does an intern get?"}'

# Filter by folder
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the refund window?", "filters": {"folder_path": "Policies"}}'

# Opt in to archived documents
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "What was the refund policy in 2024?", "include_archived": true}'
```

*(When `AUTH_REQUIRED=true`, include `-H "Authorization: Bearer <token>"` or session cookies from `POST /auth/login`.)*

### Google Drive OAuth 2.0 Setup
1. Create a **Web application** OAuth 2.0 Client ID in Google Cloud Console (Desktop/`installed` client JSONs are rejected for web redirect callbacks).
2. Add the Authorized Redirect URI matching `GOOGLE_OAUTH_REDIRECT_URI` (e.g., `http://127.0.0.1:8000/auth/google/callback`).
3. Download the JSON file to `./data/credentials_web.json` and run `chmod 600 data/credentials_web.json`.
4. Set `DRIVE_MODE=gdrive` and `GOOGLE_OAUTH_CREDENTIALS_FILE=./data/credentials_web.json` in `.env`.
5. If the OAuth consent screen is in **Testing** mode, add your Google account under **Test users**.
6. Start the backend & frontend, open **Overview**, click **Connect Google Drive**, select optional folders, and click **Sync Now**.

---

## Environment Variables

See [.env.example](.env.example) (local) and [.env.production.example](.env.production.example) (hardened production).

| Variable | Code Default | `.env.example` | Purpose |
| :--- | :--- | :--- | :--- |
| `DRIVE_MODE` | `local` | `local` | `gdrive` (live Drive API v3) or `local` (mirror folder) |
| `LOCAL_DRIVE_PATH` | `./nimbus_sample_data/drive_upload` | same | Source directory for local mirror mode |
| `GOOGLE_OAUTH_CREDENTIALS_FILE` | *(empty)* | *(empty)* | Path to Google **Web application** OAuth JSON |
| `GOOGLE_OAUTH_TOKEN_FILE` | `./data/gdrive_token.json` | same | OAuth token path (per-user copies under `data/tokens/`) |
| `GOOGLE_OAUTH_REDIRECT_URI` | `http://127.0.0.1:8000/auth/google/callback` | same | Must match Google Cloud Console Authorized Redirect URI |
| `GOOGLE_DRIVE_FOLDER_NAME` | `Nimbus_RAG_Test` | same | Root Drive folder name (override with `GOOGLE_DRIVE_FOLDER_ID`) |
| `FRONTEND_URL` | `http://localhost:5173` | same | OAuth redirect target & allowed CORS origin |
| `AUTH_REQUIRED` | `true` | `false` | Disables local login when `false`; enforces session auth when `true` |
| `ALLOW_PUBLIC_REGISTRATION` | `true` | `true` | Toggle `POST /auth/register` (`false` recommended in prod) |
| `SESSION_TTL_SECONDS` | `86400` | `86400` | Server-side session lifetime in seconds |
| `SESSION_COOKIE_SECURE` | `false` | `false` | Set `true` in production (auto-enabled for `https://` `FRONTEND_URL`) |
| `BOOTSTRAP_ADMIN_EMAIL` | *(empty)* | *(empty)* | Optional first-admin bootstrap email (never promotes non-admins) |
| `BOOTSTRAP_ADMIN_PASSWORD` | *(empty)* | *(empty)* | Optional first-admin password (remove after first startup) |
| `BOOTSTRAP_CLAIM_LEGACY_DOCS` | `false` | `false` | One-time flag to reassign `owner_id='default'` rows to bootstrap admin |
| `EMBEDDING_PROVIDER` | `sentence_transformers` | same | `sentence_transformers`, `openai`, or `hash_fallback` |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | same | Dense embedding model |
| `VECTOR_BACKEND` | `faiss` | same | `faiss` (active default) or `opensearch` (adapter only) |
| `LLM_PROVIDER` | `auto` | `auto` | `auto` (`openai` → `gemini` → `extractive`), `openai`, `gemini`, `ollama`, or `extractive` |
| `OPENAI_API_KEY` / `GEMINI_API_KEY` | *(empty)* | *(empty)* | Enables LLM synthesis & **External Knowledge** fallback |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | `http://localhost:11434` / `llama3.2` | same | Local Ollama endpoint when `LLM_PROVIDER=ollama` |
| `RATE_LIMIT_ENABLED` | `true` | `true` | Enables sliding-window in-process rate limiter |
| `MAX_FILE_SIZE_BYTES` | `26214400` | `26214400` | Maximum ingested file size (25 MB) |
| `RESTRICTED_FOLDERS` / `ARCHIVE_FOLDERS` | `Restricted` / `Archive` | same | Comma-separated RBAC & archive folder names |
| `PRIVILEGED_ROLES` | `hr_leadership,admin` | same | Roles allowed to retrieve `Restricted/` documents |

---

## API Endpoints

When `AUTH_REQUIRED=false` (current local `.env` / `.env.example`), endpoints below are open without signing in. Set `AUTH_REQUIRED=true` to enforce session authentication.

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public (minimal) | Liveness check; chunk/cache counts returned in local mode or when authenticated (`cache` is admin-only when auth is enabled) |
| `POST` | `/auth/register` | Optional (if enabled) | Register a `standard`-role user |
| `POST` | `/auth/login` | Optional | Verify `scrypt` password & issue session cookie + token |
| `POST` | `/auth/logout` | Optional | Revoke session in SQLite & clear cookie |
| `GET` | `/auth/me` | When `AUTH_REQUIRED=true` | Active session user (or local workspace user when `AUTH_REQUIRED=false`) |
| `GET` | `/auth/google/url` | When `AUTH_REQUIRED=true` | Generate CSRF- & PKCE-protected Google OAuth consent URL |
| `GET` | `/auth/google/callback` | CSRF state | Validate state/PKCE, store user-scoped `0600` token, redirect to frontend |
| `GET` | `/drive/status` | When `AUTH_REQUIRED=true` | Drive connection status (never exposes secrets/tokens) |
| `GET` | `/drive/folders` | When `AUTH_REQUIRED=true` | List accessible Google Drive folders |
| `POST` | `/drive/disconnect` | When `AUTH_REQUIRED=true` | Delete caller's OAuth token (preserves indexed documents) |
| `POST` | `/sync-drive` | When `AUTH_REQUIRED=true` | Incremental/selective sync (`force_full`, `run_in_background`, `folder_ids`, `file_ids`, `source`) |
| `GET` | `/sync-status` | When `AUTH_REQUIRED=true` | Latest sync run, `sync_version`, and owner-scoped chunk count |
| `GET` | `/documents` | When `AUTH_REQUIRED=true` | List tracked documents (`?include_trashed=true` optional) |
| `DELETE` | `/documents/{doc_id}` | When `AUTH_REQUIRED=true` | Delete document, rebuild FAISS/BM25, clear cache (`404` for other users when auth is enabled) |
| `POST` | `/ask` | When `AUTH_REQUIRED=true` | Grounded RAG Q&A returning `answer`, `sources`, `retrieved_documents`, `selected_documents`, `cited_documents`, and `citations` |
| `POST` | `/cache/clear` | Admin when `AUTH_REQUIRED=true` | Clear shared query cache (`403` for non-admins when `AUTH_REQUIRED=true`) |

---

## Database & Backup

SQLite runs in **WAL mode** with `PRAGMA foreign_keys=ON` and `PRAGMA busy_timeout=5000`. Tables created automatically by [db.py](backend/app/db.py): `meta`, `documents`, `chunks`, `sync_runs`, `users`, `sessions`, `conversations`, and `messages`. (See [ARCHITECTURE.md](ARCHITECTURE.md) for columns and indexes.)

```bash
# Safe online backup (works while server is running)
.venv/bin/python -c "import sqlite3; s=sqlite3.connect('data/nimbus_rag.db'); d=sqlite3.connect('data/backups/manual.db'); s.backup(d); d.close(); s.close()"

# Restore (stop FastAPI first)
cp data/backups/manual.db data/nimbus_rag.db
rm -f data/nimbus_rag.db-wal data/nimbus_rag.db-shm
# Restart FastAPI — missing/stale FAISS index rebuilds automatically from SQLite.
```

---

## Security Considerations & Limitations

- **Local auth vs production:** Local `.env` disables login (`AUTH_REQUIRED=false`). Before exposing Nimbus beyond localhost, copy `.env.production.example` to `.env` (`chmod 600 .env`), set `AUTH_REQUIRED=true`, `SESSION_COOKIE_SECURE=true`, terminate TLS at a reverse proxy, and review `ALLOW_PUBLIC_REGISTRATION`.
- **Secrets ignored by Git:** `.env`, `data/`, `token.json`, `credentials.json`, `client_secret*.json`, `*gdrive_token*.json`, and `service-account*.json` are excluded in [.gitignore](.gitignore).
- **Document content is untrusted:** Indirect prompt-injection lines are quarantined (`[REDACTED: untrusted instruction removed]`) before indexing and LLM prompting.
- **Single-process constraints:** Both the sliding-window rate limiter and `_sync_lock` are in-memory per process. Run a **single FastAPI worker** when using SQLite + local FAISS.
- **Local mirror IDs:** In `DRIVE_MODE=local`, document IDs are hashed from relative paths, so true multi-user isolation applies to `DRIVE_MODE=gdrive` (where Drive file IDs are globally unique).

---

## Testing & Evaluation

Verified against the current codebase:

- **Backend tests (`.venv/bin/python -m pytest -v tests/`):** **`54 passed, 7 warnings in 24.88s`** (deprecation warnings originate from FAISS/Swig).
- **Frontend build (`npm --prefix frontend run build`):** **Passed in `805ms`** (`dist/assets/index-CQmrxQ9y.js`, `209.80 kB`).
- **22-case RAG evaluation (`.venv/bin/python scripts/eval_rag.py --label docs_verified`, `K=5, N=22`):**
  - `Precision@5`: **`0.9727`** (`comparison`: `0.80`; all other 8 categories: `1.00`)
  - `Recall@5`: **`1.0`** | `MRR`: **`1.0`** | `nDCG@5`: **`1.0`** | `Faithfulness`: **`1.0`**
  - `avg_retrieval_ms`: **`4.33 ms`** (`p95`: `5.12 ms`) | `avg_total_ms`: **`5.54 ms`** (`p95`: `6.66 ms`)
  - *(Note: A 22-case fixture dataset does not guarantee identical accuracy on unseen enterprise documents.)*

```bash
# Run backend tests
.venv/bin/python -m pytest -v tests/

# Run 22-case evaluation harness
.venv/bin/python scripts/eval_rag.py --label local_check

# Regenerate SAMPLE_QUERIES.md from a clean sync_changes run
.venv/bin/python scripts/run_nimbus_eval.py

# Build React frontend
npm --prefix frontend run build
```

---

## Troubleshooting

- **`GOOGLE_OAUTH_CREDENTIALS_FILE` error or Desktop JSON rejected:** Make sure `.env` points to a **Web application** OAuth 2.0 client JSON (not `installed`/Desktop) and `GOOGLE_OAUTH_REDIRECT_URI` matches Google Cloud Console exactly.
- **Google Drive "access denied" or test-user error:** Add your Google email under **OAuth consent screen → Test users** while the app is in Testing mode.
- **Scanned PDFs return empty/skipped text:** Verify `tesseract --version` works on your `PATH` and `OCR_ENABLED=true`.
- **Stale answers after changing documents or settings:** Click **Clear cache** in **Settings** (or `POST /cache/clear`). Changing indexed documents bumps `sync_version` and clears cache automatically.
- **`Indexed Documents = 0` after switching `AUTH_REQUIRED`:** Existing pre-auth documents have `owner_id='default'`. Either keep `AUTH_REQUIRED=false` locally, or configure `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD`, and `BOOTSTRAP_CLAIM_LEGACY_DOCS=true` once to claim them under a new admin account (remove the password afterward).
- **Offline model load errors:** Once `all-MiniLM-L6-v2` is cached locally, set `HF_HUB_OFFLINE=1` when running tests or offline evaluations.
