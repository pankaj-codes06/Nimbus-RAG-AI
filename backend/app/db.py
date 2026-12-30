"""SQLite state store for incremental sync, document registry, and chunk metadata."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.app.auth import AuthenticatedUser, hash_session_token
from backend.app.models import DocumentChunk


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StateDB:
    """Thread-safe SQLite database tracking synced documents, chunks, and sync runs."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """Yield a SQLite connection under lock, committing/rolling back and ALWAYS closing."""
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._tx() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL DEFAULT 'default',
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

                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY,
                    doc_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL DEFAULT 'default',
                    file_name TEXT NOT NULL,
                    source TEXT NOT NULL,
                    folder_path TEXT NOT NULL DEFAULT '',
                    mime_type TEXT NOT NULL,
                    text TEXT NOT NULL,
                    sanitized_text TEXT NOT NULL,
                    page_number INTEGER NOT NULL DEFAULT 1,
                    chunk_index INTEGER NOT NULL DEFAULT 0,
                    section TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    access_level TEXT NOT NULL DEFAULT 'public',
                    is_archived INTEGER NOT NULL DEFAULT 0,
                    is_table INTEGER NOT NULL DEFAULT 0,
                    injection_detected INTEGER NOT NULL DEFAULT 0,
                    injection_matches TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY (doc_id) REFERENCES documents(doc_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS sync_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_id TEXT NOT NULL DEFAULT 'default',
                    started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    sync_version INTEGER NOT NULL,
                    summary_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'standard',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked_at REAL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    owner_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    sources_json TEXT NOT NULL DEFAULT '[]',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_chunks_doc_id ON chunks(doc_id);
                CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(content_hash);
                CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE INDEX IF NOT EXISTS idx_conversations_owner ON conversations(owner_id);
                CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id);
                """
            )
            # Safe idempotent migrations for pre-existing databases (preserves all rows!)
            self._ensure_column(conn, "documents", "owner_id", "TEXT NOT NULL DEFAULT 'default'")
            self._ensure_column(conn, "chunks", "owner_id", "TEXT NOT NULL DEFAULT 'default'")
            self._ensure_column(conn, "sync_runs", "owner_id", "TEXT NOT NULL DEFAULT 'default'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_owner ON documents(owner_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chunks_owner ON chunks(owner_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sync_runs_owner ON sync_runs(owner_id)")
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('sync_version', '0')"
            )

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def get_sync_version(self) -> int:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'sync_version'"
            ).fetchone()
            return int(row["value"]) if row else 0

    def bump_sync_version(self) -> int:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'sync_version'"
            ).fetchone()
            current = (int(row["value"]) if row else 0) + 1
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('sync_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(current),),
            )
            return current

    def get_document(self, doc_id: str, owner_id: str | None = None) -> dict[str, Any] | None:
        with self._tx() as conn:
            if owner_id is not None:
                row = conn.execute(
                    "SELECT * FROM documents WHERE doc_id = ? AND owner_id = ?",
                    (doc_id, owner_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM documents WHERE doc_id = ?", (doc_id,)
                ).fetchone()
            return dict(row) if row else None

    def list_documents(
        self,
        include_trashed: bool = False,
        owner_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_trashed:
            clauses.append("trashed = 0")
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT * FROM documents {where} ORDER BY folder_path, file_name",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_document(self, record: dict[str, Any]) -> None:
        record = dict(record)
        record.setdefault("last_synced_at", _utc_now())
        owner_id = str(record.setdefault("owner_id", "default"))
        doc_id = str(record["doc_id"])
        columns = list(record.keys())
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(
            f"{col} = excluded.{col}" for col in columns if col not in {"doc_id", "owner_id"}
        )
        sql = (
            f"INSERT INTO documents ({', '.join(columns)}) VALUES ({placeholders}) "
            f"ON CONFLICT(doc_id) DO UPDATE SET {updates}"
        )
        with self._tx() as conn:
            existing = conn.execute(
                "SELECT owner_id FROM documents WHERE doc_id = ?", (doc_id,)
            ).fetchone()
            if existing is not None and existing["owner_id"] != owner_id:
                raise PermissionError(
                    f"Document ID '{doc_id}' is already owned by another account."
                )
            conn.execute(sql, [record[c] for c in columns])

    def update_document_rename(
        self,
        doc_id: str,
        file_name: str,
        folder_path: str,
        access_level: str,
        is_archived: bool,
        modified_time: str,
        owner_id: str | None = None,
    ) -> None:
        """Update document & chunk metadata in-place when a Drive file is renamed/moved."""
        with self._tx() as conn:
            if owner_id is not None:
                conn.execute(
                    """
                    UPDATE documents
                    SET file_name = ?, folder_path = ?, access_level = ?, is_archived = ?,
                        modified_time = ?, last_synced_at = ?
                    WHERE doc_id = ? AND owner_id = ?
                    """,
                    (file_name, folder_path, access_level, int(is_archived), modified_time, _utc_now(), doc_id, owner_id),
                )
                conn.execute(
                    """
                    UPDATE chunks
                    SET file_name = ?, folder_path = ?, access_level = ?, is_archived = ?
                    WHERE doc_id = ? AND owner_id = ?
                    """,
                    (file_name, folder_path, access_level, int(is_archived), doc_id, owner_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE documents
                    SET file_name = ?, folder_path = ?, access_level = ?, is_archived = ?,
                        modified_time = ?, last_synced_at = ?
                    WHERE doc_id = ?
                    """,
                    (file_name, folder_path, access_level, int(is_archived), modified_time, _utc_now(), doc_id),
                )
                conn.execute(
                    """
                    UPDATE chunks
                    SET file_name = ?, folder_path = ?, access_level = ?, is_archived = ?
                    WHERE doc_id = ?
                    """,
                    (file_name, folder_path, access_level, int(is_archived), doc_id),
                )

    def mark_document_trashed(self, doc_id: str, owner_id: str | None = None) -> bool:
        with self._tx() as conn:
            if owner_id is not None:
                cur = conn.execute(
                    """
                    UPDATE documents
                    SET trashed = 1, status = 'deleted', status_reason = 'Removed or trashed in Drive',
                        chunk_count = 0, last_synced_at = ?
                    WHERE doc_id = ? AND owner_id = ?
                    """,
                    (_utc_now(), doc_id, owner_id),
                )
                conn.execute("DELETE FROM chunks WHERE doc_id = ? AND owner_id = ?", (doc_id, owner_id))
            else:
                cur = conn.execute(
                    """
                    UPDATE documents
                    SET trashed = 1, status = 'deleted', status_reason = 'Removed or trashed in Drive',
                        chunk_count = 0, last_synced_at = ?
                    WHERE doc_id = ?
                    """,
                    (_utc_now(), doc_id),
                )
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            return cur.rowcount > 0

    def replace_chunks(
        self,
        doc_id: str,
        chunks: list[DocumentChunk],
        owner_id: str | None = None,
    ) -> None:
        with self._tx() as conn:
            if owner_id is not None:
                existing = conn.execute(
                    "SELECT owner_id FROM documents WHERE doc_id = ?", (doc_id,)
                ).fetchone()
                if existing is not None and existing["owner_id"] != owner_id:
                    raise PermissionError(
                        f"Cannot modify chunks for document '{doc_id}' owned by another account."
                    )
                conn.execute(
                    "DELETE FROM chunks WHERE doc_id = ? AND owner_id = ?",
                    (doc_id, owner_id),
                )
            else:
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                """
                INSERT INTO chunks (
                    chunk_id, doc_id, owner_id, file_name, source, folder_path, mime_type,
                    text, sanitized_text, page_number, chunk_index, section,
                    content_hash, access_level, is_archived, is_table,
                    injection_detected, injection_matches, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.chunk_id,
                        c.doc_id,
                        c.owner_id or owner_id or "default",
                        c.file_name,
                        c.source,
                        c.folder_path,
                        c.mime_type,
                        c.text,
                        c.sanitized_text,
                        c.page_number,
                        c.chunk_index,
                        c.section,
                        c.content_hash,
                        c.access_level,
                        int(c.is_archived),
                        int(c.is_table),
                        int(c.injection_detected),
                        json.dumps(c.injection_matches),
                        json.dumps(c.metadata),
                    )
                    for c in chunks
                ],
            )

    def delete_chunks_for_doc(self, doc_id: str, owner_id: str | None = None) -> None:
        with self._tx() as conn:
            if owner_id is not None:
                conn.execute(
                    "DELETE FROM chunks WHERE doc_id = ? AND owner_id = ?",
                    (doc_id, owner_id),
                )
            else:
                conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))

    def load_all_chunks(self, owner_id: str | None = None) -> list[DocumentChunk]:
        with self._tx() as conn:
            if owner_id is not None:
                rows = conn.execute(
                    """
                    SELECT c.* FROM chunks c
                    JOIN documents d ON d.doc_id = c.doc_id
                    WHERE d.trashed = 0 AND d.status = 'indexed' AND d.is_duplicate = 0
                      AND c.owner_id = d.owner_id
                      AND c.owner_id = ?
                    ORDER BY c.doc_id, c.chunk_index
                    """,
                    (owner_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT c.* FROM chunks c
                    JOIN documents d ON d.doc_id = c.doc_id
                    WHERE d.trashed = 0 AND d.status = 'indexed' AND d.is_duplicate = 0
                      AND c.owner_id = d.owner_id
                    ORDER BY c.doc_id, c.chunk_index
                    """
                ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def get_chunks_for_doc(self, doc_id: str, owner_id: str | None = None) -> list[DocumentChunk]:
        with self._tx() as conn:
            if owner_id is not None:
                rows = conn.execute(
                    "SELECT * FROM chunks WHERE doc_id = ? AND owner_id = ? ORDER BY chunk_index",
                    (doc_id, owner_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM chunks WHERE doc_id = ? ORDER BY chunk_index",
                    (doc_id,),
                ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def find_duplicates_of(self, doc_id: str, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._tx() as conn:
            if owner_id is not None:
                rows = conn.execute(
                    "SELECT * FROM documents WHERE duplicate_of_doc_id = ? AND owner_id = ? AND trashed = 0",
                    (doc_id, owner_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM documents WHERE duplicate_of_doc_id = ? AND trashed = 0",
                    (doc_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def find_active_by_hash(
        self,
        content_hash: str,
        exclude_doc_id: str | None = None,
        owner_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["content_hash = ?", "trashed = 0", "status IN ('indexed', 'skipped_duplicate')"]
        params: list[Any] = [content_hash]
        if exclude_doc_id:
            clauses.append("doc_id != ?")
            params.append(exclude_doc_id)
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT * FROM documents WHERE {' AND '.join(clauses)}",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def record_sync_run(
        self,
        started_at: str,
        finished_at: str,
        source: str,
        sync_version: int,
        summary: dict[str, Any],
        owner_id: str = "default",
    ) -> int:
        with self._tx() as conn:
            cur = conn.execute(
                """
                INSERT INTO sync_runs (owner_id, started_at, finished_at, source, sync_version, summary_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (owner_id, started_at, finished_at, source, sync_version, json.dumps(summary)),
            )
            return int(cur.lastrowid)

    def get_last_sync_run(self, owner_id: str | None = None) -> dict[str, Any] | None:
        with self._tx() as conn:
            if owner_id is not None:
                row = conn.execute(
                    "SELECT * FROM sync_runs WHERE owner_id = ? ORDER BY run_id DESC LIMIT 1",
                    (owner_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM sync_runs ORDER BY run_id DESC LIMIT 1"
                ).fetchone()
            if not row:
                return None
            out = dict(row)
            out["summary"] = json.loads(out.pop("summary_json"))
            return out

    # --- Users, sessions & ownership helpers ---

    def create_user(
        self,
        user_id: str,
        email: str,
        display_name: str,
        password_hash: str,
        role: str = "standard",
    ) -> AuthenticatedUser:
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, email, display_name, password_hash, role, is_active, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (user_id, email, display_name, password_hash, role, _utc_now()),
            )
        return AuthenticatedUser(
            user_id=user_id,
            email=email,
            display_name=display_name,
            role=role,
            is_active=True,
        )

    def get_user_row_by_email(self, email: str) -> dict[str, Any] | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> AuthenticatedUser | None:
        with self._tx() as conn:
            row = conn.execute(
                "SELECT user_id, email, display_name, role, is_active FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if not row or not row["is_active"]:
                return None
            return AuthenticatedUser(
                user_id=row["user_id"],
                email=row["email"],
                display_name=row["display_name"],
                role=row["role"],
                is_active=bool(row["is_active"]),
            )

    def create_session(self, raw_token: str, user_id: str, ttl_seconds: int) -> float:
        now = time.time()
        expires_at = now + ttl_seconds
        token_hash = hash_session_token(raw_token)
        with self._tx() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE expires_at < ? OR revoked_at IS NOT NULL",
                (now,),
            )
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, now, expires_at),
            )
        return expires_at

    def get_session_user(self, raw_token: str) -> AuthenticatedUser | None:
        if not raw_token:
            return None
        now = time.time()
        token_hash = hash_session_token(raw_token)
        with self._tx() as conn:
            row = conn.execute(
                """
                SELECT u.user_id, u.email, u.display_name, u.role, u.is_active,
                       s.expires_at, s.revoked_at
                FROM sessions s
                JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            if row["revoked_at"] is not None or float(row["expires_at"]) <= now:
                return None
            if not row["is_active"]:
                return None
            return AuthenticatedUser(
                user_id=row["user_id"],
                email=row["email"],
                display_name=row["display_name"],
                role=row["role"],
                is_active=True,
            )

    def revoke_session(self, raw_token: str) -> bool:
        if not raw_token:
            return False
        token_hash = hash_session_token(raw_token)
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (time.time(), token_hash),
            )
            return cur.rowcount > 0

    def revoke_all_user_sessions(self, user_id: str) -> int:
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (time.time(), user_id),
            )
            return cur.rowcount

    def claim_legacy_owner_records(self, new_owner_id: str) -> int:
        """Reassign pre-migration 'default' records to a designated owner (opt-in only)."""
        with self._tx() as conn:
            c1 = conn.execute(
                "UPDATE documents SET owner_id = ? WHERE owner_id = 'default'",
                (new_owner_id,),
            ).rowcount
            conn.execute(
                "UPDATE chunks SET owner_id = ? WHERE owner_id = 'default'",
                (new_owner_id,),
            )
            conn.execute(
                "UPDATE sync_runs SET owner_id = ? WHERE owner_id = 'default'",
                (new_owner_id,),
            )
            return c1

    def align_chunks_with_document_owners(self) -> int:
        """Repair stale chunk ownership in shared-workspace mode.

        Chunks are always subordinate to their document. This repair is called only
        when authentication is disabled, where the app intentionally uses one shared
        workspace and does not enforce per-user isolation.
        """
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE chunks
                SET owner_id = (
                    SELECT d.owner_id FROM documents d WHERE d.doc_id = chunks.doc_id
                )
                WHERE EXISTS (
                    SELECT 1 FROM documents d
                    WHERE d.doc_id = chunks.doc_id AND d.owner_id != chunks.owner_id
                )
                """
            )
            return cur.rowcount

    def count_chunks_for_owner(self, owner_id: str) -> int:
        with self._tx() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM chunks c
                JOIN documents d ON d.doc_id = c.doc_id
                WHERE d.trashed = 0 AND d.status = 'indexed' AND d.is_duplicate = 0
                  AND c.owner_id = d.owner_id
                  AND c.owner_id = ?
                """,
                (owner_id,),
            ).fetchone()
            return int(row[0]) if row else 0

    @staticmethod
    def _row_to_chunk(row: sqlite3.Row) -> DocumentChunk:
        keys = row.keys()
        owner_id = row["owner_id"] if "owner_id" in keys and row["owner_id"] else "default"
        return DocumentChunk(
            chunk_id=row["chunk_id"],
            doc_id=row["doc_id"],
            file_name=row["file_name"],
            source=row["source"],
            folder_path=row["folder_path"],
            mime_type=row["mime_type"],
            text=row["text"],
            sanitized_text=row["sanitized_text"],
            page_number=row["page_number"],
            chunk_index=row["chunk_index"],
            section=row["section"],
            content_hash=row["content_hash"],
            access_level=row["access_level"],
            is_archived=bool(row["is_archived"]),
            is_table=bool(row["is_table"]),
            injection_detected=bool(row["injection_detected"]),
            injection_matches=json.loads(row["injection_matches"] or "[]"),
            metadata=json.loads(row["metadata_json"] or "{}"),
            owner_id=owner_id,
        )
