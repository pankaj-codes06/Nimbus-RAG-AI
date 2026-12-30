# Nimbus RAG over Google Drive

An end-to-end, multi-user **Retrieval-Augmented Generation (RAG)** platform over Google Drive built with **FastAPI**, **SQLite**, **FAISS**, **BM25 + RRF**, **SentenceTransformers**, and a **React + Vite (JavaScript/JSX)** frontend.

## Architecture Overview

```mermaid
flowchart LR
    UI["React + Vite Frontend\n(Auth, Overview, AI Chat, Documents, Settings)"] --> API["FastAPI Backend\n(Auth, RBAC, Rate Limits, Headers)"]
    API --> GD["Google Drive API v3 (OAuth 2.0 / Service Account)\nor Local Mirror"]
    GD --> P["Processing Pipeline\n(PDF/OCR/Tables, DOCX, TXT, Chunker, Injection Defense)"]
    P --> E["SentenceTransformers\n(all-MiniLM-L6-v2)"]
    E --> V["FAISS IndexFlatIP + BM25Okapi\n(Owner-Scoped RRF Fusion)"]
    P --> DB[("SQLite WAL State DB\n(Users, Sessions, Documents, Chunks, Sync Runs)")]
    V --> A["Grounded Answer Layer\n(Query-Aware Extractive / OpenAI / Gemini / Ollama)"]
    DB --> A
    A --> API
```

### Key Capabilities
- **Authentication & RBAC**: Local `scrypt` password hashing, opaque SHA-256-hashed server-side sessions (`HttpOnly`, `SameSite=Lax`, optional `Secure` cookie + `Bearer` token), instant logout revocation, configurable session TTL, and fail-closed `AUTH_REQUIRED=true` by default. Client-supplied `user_role` is **never** trusted when auth is enabled.
- **Multi-user isolation**: Every document, chunk, duplicate check, sync record, cache key, and Google Drive OAuth token is strictly scoped to `owner_id`. Cross-user `doc_id` overwrites and cross-user deletions are blocked at the database layer.
- **Google Drive integration**: Web-flow OAuth 2.0 with single-use CSRF `state` + PKCE `code_verifier` bound to the initiating `user_id`, per-user `0600` token files (`data/tokens/`), auto-refresh, disconnect, nested folder traversal, selective folder sync (never deletes documents outside scope), and atomic `.part` downloads.
- **Document processing**: PyMuPDF table extraction, Tesseract OCR fallback for scanned PDFs, DOCX body-order parsing, Latin-1/Windows-1252 fallback, prompt-injection quarantine, SHA-256 exact dedup, archive exclusion, and section-aware chunking.
- **Hybrid RAG & grounded citations**: FAISS + BM25Okapi fused with RRF, morphological coverage matching, meta/README example-query exclusion, domain-aware security SOP prioritization, cross-section deduplication, and chunk-level citations (`[file_name, p. X, chunk Y]`).
- **Resilience & API security**: Configurable sliding-window rate limiting (`429` + `Retry-After`), 25 MB file-size limit, path-traversal sanitization, scoped CORS, security headers (`nosniff`, `DENY`, `no-store` on `/auth/*`), sanitized 500 errors, online SQLite backups, and automatic FAISS corruption recovery from SQLite.

## Repository Layout

```text
├── backend/
│   ├── api/            # main.py, answerer.py, schemas.py
│   ├── app/            # auth.py, cache.py, config.py, db.py, models.py, pipeline.py, rate_limit.py
│   ├── connectors/     # base.py, gdrive.py, local.py
│   ├── embedding/      # embedder.py
│   ├── processing/     # chunker.py, cleaner.py, parser.py, security.py
│   └── search/         # bm25.py, hybrid.py, query_intent.py, vector_store.py
├── frontend/           # React + Vite (JavaScript/JSX, CSS3, Lucide React)
│   └── src/            # App.jsx, context/, hooks/, pages/, components/, services/api.js, styles/
├── scripts/            # eval_rag.py (22-case IR/faithfulness), run_nimbus_eval.py
├── tests/              # 45+ pytest tests (e2e, OAuth, audit, security, multi-user isolation)
├── nimbus_sample_data/ # Sample corpus & sync_changes fixtures
├── .env.example        # Local development configuration template
├── .env.production.example  # Hardened production configuration template (no real secrets)
├── Dockerfile
└── docker-compose.yml
```

## Local Development Setup

### 1. Backend

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --reload
```

> **OCR requirement**: Install Tesseract (`brew install tesseract` on macOS or `apt install tesseract-ocr` on Linux) for scanned PDFs.

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api/*` to `http://127.0.0.1:8000` by default, so local development does not need a frontend `.env` file. To use a different backend, create `frontend/.env` with `VITE_USE_PROXY=false` and `VITE_API_BASE_URL=http://127.0.0.1:8000` (replace the URL with the backend address).

### 3. First-Admin Bootstrap

On first startup with `AUTH_REQUIRED=true`, configure these variables in `.env` to create an initial admin account (existing non-admin accounts are **never** implicitly promoted):

```env
BOOTSTRAP_ADMIN_EMAIL=admin@yourcompany.com
BOOTSTRAP_ADMIN_PASSWORD=replace-with-a-strong-unique-password
BOOTSTRAP_CLAIM_LEGACY_DOCS=false   # set true ONCE only if claiming pre-migration owner_id='default' rows
```

Remove `BOOTSTRAP_ADMIN_PASSWORD` from `.env` after the account is created.

## Google OAuth 2.0 Configuration

1. In Google Cloud Console, create an **OAuth 2.0 Client ID** of type **Web application** (Desktop/`installed` clients are rejected for web redirect callbacks).
2. Add the Authorized Redirect URI matching `GOOGLE_OAUTH_REDIRECT_URI` (e.g., `http://127.0.0.1:8000/auth/google/callback` for dev or `https://api.yourdomain.com/auth/google/callback` for prod).
3. Download the JSON file to `./data/credentials_web.json` with `chmod 600 data/credentials_web.json`.
4. Set `DRIVE_MODE=gdrive` and `GOOGLE_OAUTH_CREDENTIALS_FILE=./data/credentials_web.json` in `.env`.
5. While in Google OAuth Testing mode, add your Google email as a **Test user**.
6. Note: Never commit `.env`, `data/credentials_web.json`, `data/gdrive_token.json`, or `data/tokens/` (all are ignored by `.gitignore`).

## Environment Variable Reference

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `DRIVE_MODE` | `local` | `gdrive` (live Drive API v3) or `local` (mirror folder) |
| `AUTH_REQUIRED` | `false` (local template) | Enforce session auth on protected API endpoints; set `true` for production |
| `ALLOW_PUBLIC_REGISTRATION` | `true` | Set `false` in production to restrict sign-ups |
| `SESSION_TTL_SECONDS` | `86400` | Server-side session expiry (seconds) |
| `SESSION_COOKIE_SECURE` | `false` | Set `true` in production (auto-enabled for `https://` `FRONTEND_URL`) |
| `BOOTSTRAP_ADMIN_EMAIL` | *(empty)* | Optional first-admin bootstrap email |
| `BOOTSTRAP_ADMIN_PASSWORD` | *(empty)* | Optional first-admin bootstrap password (never logged) |
| `BOOTSTRAP_CLAIM_LEGACY_DOCS` | `false` | Reassign legacy `owner_id='default'` rows to bootstrap admin |
| `RATE_LIMIT_ENABLED` | `true` | Enable in-process sliding-window rate limiter |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | `120` | General API rate limit per user/IP |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `15` | Auth endpoint limit (`/auth/*`) |
| `RATE_LIMIT_ASK_PER_MINUTE` | `30` | Query endpoint limit (`/ask`) |
| `RATE_LIMIT_SYNC_PER_MINUTE` | `10` | Sync endpoint limit (`/sync-drive`) |
| `MAX_FILE_SIZE_BYTES` | `26214400` | Max ingested file size (25 MB) |
| `FRONTEND_URL` | `http://localhost:5173` | Allowed CORS origin & OAuth redirect target |
| `LLM_PROVIDER` | `auto` | `auto`, `openai`, `gemini`, `ollama`, or `extractive` |
| `RESTRICTED_FOLDERS` | `Restricted` | Comma-separated RBAC-restricted folder names |
| `ARCHIVE_FOLDERS` | `Archive` | Comma-separated archived folder names |
| `PRIVILEGED_ROLES` | `hr_leadership,admin` | Roles permitted to retrieve `Restricted/` docs |

When an OpenAI, Gemini, or Ollama provider is configured, chat can answer from general knowledge if document retrieval has no answer and labels that response **External Knowledge**. For mixed answers, document-backed claims stay tied to retrieved citations, while unsupported details are separated under **External Knowledge**. Citations that do not match retrieved chunks are removed. If `LLM_PROVIDER=auto` has no API key configured, Nimbus uses extractive answers and does not make external-knowledge calls.

See [.env.production.example](.env.production.example) for a complete hardened production template.

## Production HTTPS & Cookie Settings

1. Terminate TLS at a reverse proxy (Nginx, Caddy, Cloudflare, or cloud load balancer).
2. Copy `.env.production.example` to `.env` (`chmod 600 .env`) and set:
   - `AUTH_REQUIRED=true`
   - `ALLOW_PUBLIC_REGISTRATION=false` (unless self-service signup is intended)
   - `SESSION_COOKIE_SECURE=true`
   - `FRONTEND_URL=https://app.yourdomain.com`
   - `GOOGLE_OAUTH_REDIRECT_URI=https://api.yourdomain.com/auth/google/callback`
3. Build frontend static assets (`npm --prefix frontend run build`) and serve `frontend/dist/` behind HTTPS, proxying `/api/*` to the FastAPI process.

## Database Backup & Restore

Use SQLite's online `.backup()` API (safe while WAL mode is active):

```bash
# Backup
.venv/bin/python -c "import sqlite3; s=sqlite3.connect('data/nimbus_rag.db'); d=sqlite3.connect('data/backups/manual.db'); s.backup(d); d.close(); s.close()"

# Restore (stop the API server first!)
cp data/backups/manual.db data/nimbus_rag.db
rm -f data/nimbus_rag.db-wal data/nimbus_rag.db-shm
# Restart FastAPI — if FAISS is stale/missing, it rebuilds automatically from SQLite.
```

## API Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public (minimal) | Liveness check; chunk/cache counts returned only when authenticated (cache stats admin-only) |
| `POST` | `/auth/register` | Public (if enabled) | Register standard-role user |
| `POST` | `/auth/login` | Public | Verify password & create hashed session |
| `POST` | `/auth/logout` | Public | Revoke session & clear cookie |
| `GET` | `/auth/me` | Required | Current authenticated user profile |
| `GET` | `/auth/google/url` | Required | Generate CSRF- & PKCE-protected Google OAuth URL |
| `GET` | `/auth/google/callback` | CSRF state | Validate state/PKCE, store per-user `0600` token |
| `GET` | `/drive/status` | Required | Per-user Drive connection status (no secrets) |
| `GET` | `/drive/folders` | Required | List caller's accessible Drive folders |
| `POST` | `/drive/disconnect` | Required | Delete caller's OAuth token only |
| `POST` | `/sync-drive` | Required | Incremental/selective sync scoped to caller |
| `GET` | `/sync-status` | Required | Caller's latest sync run & chunk count |
| `GET` | `/documents` | Required | List caller's documents |
| `DELETE` | `/documents/{doc_id}` | Required | Delete caller's document (`404` for others') |
| `POST` | `/ask` | Required | Grounded RAG Q&A with owner isolation & citations |
| `POST` | `/cache/clear` | **Admin only** | Clear shared query cache (`403` for non-admins) |

## Deployment Checklist

- [ ] `.env` created from `.env.production.example` with `chmod 600 .env` and strong unique passwords/keys
- [ ] `AUTH_REQUIRED=true`, `SESSION_COOKIE_SECURE=true`, `ALLOW_PUBLIC_REGISTRATION` reviewed
- [ ] `BOOTSTRAP_ADMIN_PASSWORD` removed after first admin account is created
- [ ] Google OAuth Web client JSON at `data/credentials_web.json` (`chmod 600`) with exact HTTPS redirect URI
- [ ] TLS terminated at reverse proxy; frontend served over HTTPS
- [ ] Automated daily backups of `data/nimbus_rag.db` configured
- [ ] `pytest -v tests/` and `npm --prefix frontend run build` passing

## Known Scaling Limitations

- **Single-process rate limiter**: `SlidingWindowRateLimiter` is in-memory per worker. Enforce rate limits at a reverse proxy or Redis for multi-worker deployments.
- **SQLite + local FAISS**: Best suited for single-node deployments and small-to-medium teams. For horizontal scaling or large multi-tenant workloads, migrate state to PostgreSQL and vectors to pgvector or OpenSearch (`VECTOR_BACKEND=opensearch`).
- **Local mirror `doc_id`s**: In `DRIVE_MODE=local`, document IDs are derived from relative paths, so multi-user isolation is intended for `DRIVE_MODE=gdrive` (where Drive file IDs are globally unique).
- **Single-node sync lock**: `_sync_lock` coordinates writes within a single API process; run one FastAPI worker with SQLite + local FAISS.

## Testing & Verification

```bash
# Backend test suite
.venv/bin/python -m pytest -v tests/

# 22-case RAG evaluation harness
.venv/bin/python scripts/eval_rag.py --label final_check

# Frontend production build
npm --prefix frontend run build
```
