"""SQLite + FTS5 storage engine for Dusker (vault.db)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS personas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    md_path TEXT NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    persona TEXT NOT NULL DEFAULT 'default',
    doc_date TEXT,
    file_type TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    indexed_content TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_files_persona_date ON files(persona, doc_date);

CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    path,
    persona UNINDEXED,
    doc_date UNINDEXED,
    summary,
    tags,
    indexed_content,
    content='files',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS files_ai AFTER INSERT ON files BEGIN
    INSERT INTO files_fts(rowid, path, persona, doc_date, summary, tags, indexed_content)
    VALUES (new.id, new.path, new.persona, new.doc_date, new.summary, new.tags, new.indexed_content);
END;

CREATE TRIGGER IF NOT EXISTS files_ad AFTER DELETE ON files BEGIN
    INSERT INTO files_fts(files_fts, rowid, path, persona, doc_date, summary, tags, indexed_content)
    VALUES ('delete', old.id, old.path, old.persona, old.doc_date, old.summary, old.tags, old.indexed_content);
END;

CREATE TRIGGER IF NOT EXISTS files_au AFTER UPDATE ON files BEGIN
    INSERT INTO files_fts(files_fts, rowid, path, persona, doc_date, summary, tags, indexed_content)
    VALUES ('delete', old.id, old.path, old.persona, old.doc_date, old.summary, old.tags, old.indexed_content);
    INSERT INTO files_fts(rowid, path, persona, doc_date, summary, tags, indexed_content)
    VALUES (new.id, new.path, new.persona, new.doc_date, new.summary, new.tags, new.indexed_content);
END;

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona TEXT NOT NULL DEFAULT 'default',
    fact_text TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    supersedes_id INTEGER REFERENCES facts(id),
    source_path TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_facts_active ON facts(persona, is_active);

CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    fact_text,
    persona UNINDEXED,
    content='facts',
    content_rowid='id',
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, fact_text, persona)
    VALUES (new.id, new.fact_text, new.persona);
END;

CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, fact_text, persona)
    VALUES ('delete', old.id, old.fact_text, old.persona);
END;

CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, fact_text, persona)
    VALUES ('delete', old.id, old.fact_text, old.persona);
    INSERT INTO facts_fts(rowid, fact_text, persona)
    VALUES (new.id, new.fact_text, new.persona);
END;

CREATE TABLE IF NOT EXISTS work_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_date TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    source TEXT NOT NULL,
    app_or_repo TEXT NOT NULL,
    branch TEXT DEFAULT '',
    window_or_commit_summary TEXT NOT NULL,
    duration_mins REAL NOT NULL DEFAULT 0,
    persona TEXT NOT NULL DEFAULT 'default',
    UNIQUE(session_date, source, app_or_repo, branch, started_at, window_or_commit_summary)
);

CREATE INDEX IF NOT EXISTS idx_work_sessions_date ON work_sessions(session_date, persona);

CREATE TABLE IF NOT EXISTS agent_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL DEFAULT 'default',
    persona TEXT NOT NULL DEFAULT 'default',
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    tools_json TEXT NOT NULL DEFAULT '[]',
    offline INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_messages(session_id, id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_fts_query(query: str) -> str:
    """Convert raw user query into safe FTS5 terms without syntax errors."""
    tokens = [
        "".join(ch for ch in tok if ch.isalnum() or ch in ("_", "-"))
        for tok in query.strip().split()
    ]
    cleaned = [f'"{tok}"' for tok in tokens if tok]
    return " OR ".join(cleaned) if cleaned else '""'


class VaultDB:
    """Thread-safe, WAL-mode wrapper over vault.db."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # --- State ---
    def get_state(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM agent_state WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_state(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    # --- Personas ---
    def upsert_persona(self, persona_id: str, name: str, md_path: str, token_estimate: int) -> None:
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO personas(id, name, md_path, token_estimate, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    md_path = excluded.md_path,
                    token_estimate = excluded.token_estimate,
                    updated_at = excluded.updated_at
                """,
                (persona_id, name, md_path, token_estimate, now),
            )

    def list_personas(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM personas ORDER BY id").fetchall()
            return [dict(r) for r in rows]

    # --- Files & FTS5 ---
    def get_file_hash(self, path: str) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT content_hash FROM files WHERE path = ?", (path,)).fetchone()
            return row["content_hash"] if row else None

    def upsert_file(
        self,
        path: str,
        persona: str,
        doc_date: str | None,
        file_type: str,
        summary: str,
        tags: str,
        content_hash: str,
        indexed_content: str,
    ) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO files(path, persona, doc_date, file_type, summary, tags, content_hash, indexed_content, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    persona = excluded.persona,
                    doc_date = excluded.doc_date,
                    file_type = excluded.file_type,
                    summary = excluded.summary,
                    tags = excluded.tags,
                    content_hash = excluded.content_hash,
                    indexed_content = excluded.indexed_content,
                    updated_at = excluded.updated_at
                """,
                (path, persona, doc_date, file_type, summary, tags, content_hash, indexed_content, now),
            )
            if cur.lastrowid:
                return int(cur.lastrowid)
            row = conn.execute("SELECT id FROM files WHERE path = ?", (path,)).fetchone()
            return int(row["id"])

    def search_files(
        self,
        query: str,
        persona: str = "default",
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        fts_q = sanitize_fts_query(query)
        sql = """
            SELECT f.id, f.path, f.persona, f.doc_date, f.file_type, f.summary, f.tags, f.updated_at,
                   bm25(files_fts) AS rank
            FROM files_fts
            JOIN files f ON files_fts.rowid = f.id
            WHERE files_fts MATCH ?
              AND f.persona = ?
        """
        params: list[Any] = [fts_q, persona]
        if start_date:
            sql += " AND (f.doc_date IS NULL OR f.doc_date >= ?)"
            params.append(start_date)
        if end_date:
            sql += " AND (f.doc_date IS NULL OR f.doc_date <= ?)"
            params.append(end_date)
        sql += " ORDER BY rank ASC, f.updated_at DESC LIMIT ?"
        params.append(limit)

        with self.connect() as conn:
            if fts_q == '""':
                fallback_sql = """
                    SELECT id, path, persona, doc_date, file_type, summary, tags, updated_at, 0.0 AS rank
                    FROM files
                    WHERE persona = ?
                """
                fb_params: list[Any] = [persona]
                if start_date:
                    fallback_sql += " AND (doc_date IS NULL OR doc_date >= ?)"
                    fb_params.append(start_date)
                if end_date:
                    fallback_sql += " AND (doc_date IS NULL OR doc_date <= ?)"
                    fb_params.append(end_date)
                fallback_sql += " ORDER BY doc_date DESC, updated_at DESC LIMIT ?"
                fb_params.append(limit)
                rows = conn.execute(fallback_sql, fb_params).fetchall()
                return [dict(r) for r in rows]

            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    # --- Facts ---
    def upsert_fact(
        self,
        persona: str,
        fact_text: str,
        supersedes_id: int | None = None,
        source_path: str | None = None,
    ) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            if supersedes_id is not None:
                conn.execute(
                    "UPDATE facts SET is_active = 0 WHERE id = ? AND persona = ?",
                    (supersedes_id, persona),
                )
            cur = conn.execute(
                """
                INSERT INTO facts(persona, fact_text, is_active, supersedes_id, source_path, created_at)
                VALUES (?, ?, 1, ?, ?, ?)
                """,
                (persona, fact_text, supersedes_id, source_path, now),
            )
            return int(cur.lastrowid)

    def search_facts(
        self,
        query: str,
        persona: str = "default",
        active_only: bool = True,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        fts_q = sanitize_fts_query(query)
        with self.connect() as conn:
            if fts_q == '""':
                sql = "SELECT id, persona, fact_text, is_active, supersedes_id, source_path, created_at FROM facts WHERE persona = ?"
                params: list[Any] = [persona]
                if active_only:
                    sql += " AND is_active = 1"
                sql += " ORDER BY created_at DESC LIMIT ?"
                params.append(limit)
                return [dict(r) for r in conn.execute(sql, params).fetchall()]

            sql = """
                SELECT fa.id, fa.persona, fa.fact_text, fa.is_active, fa.supersedes_id, fa.source_path, fa.created_at
                FROM facts_fts
                JOIN facts fa ON facts_fts.rowid = fa.id
                WHERE facts_fts MATCH ? AND fa.persona = ?
            """
            params = [fts_q, persona]
            if active_only:
                sql += " AND fa.is_active = 1"
            sql += " ORDER BY bm25(facts_fts) ASC, fa.created_at DESC LIMIT ?"
            params.append(limit)
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    # --- Work Sessions ---
    def record_work_sessions(self, sessions: list[dict[str, Any]]) -> int:
        if not sessions:
            return 0
        inserted = 0
        with self.connect() as conn:
            for s in sessions:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO work_sessions(
                        session_date, started_at, ended_at, source, app_or_repo,
                        branch, window_or_commit_summary, duration_mins, persona
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s["session_date"],
                        s["started_at"],
                        s["ended_at"],
                        s["source"],
                        s["app_or_repo"],
                        s.get("branch", ""),
                        s["window_or_commit_summary"],
                        float(s.get("duration_mins", 0.0)),
                        s.get("persona", "default"),
                    ),
                )
                inserted += cur.rowcount
        return inserted

    def get_work_sessions(
        self,
        session_date: str,
        persona: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM work_sessions WHERE session_date = ?"
        params: list[Any] = [session_date]
        if persona:
            sql += " AND persona = ?"
            params.append(persona)
        sql += " ORDER BY started_at ASC"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_recent_work_sessions(
        self,
        persona: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM work_sessions"
        params: list[Any] = []
        if persona:
            sql += " WHERE persona = ?"
            params.append(persona)
        sql += " ORDER BY session_date DESC, started_at DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    # --- Chat History ---
    def add_chat_message(
        self,
        session_id: str,
        persona: str,
        role: str,
        content: str,
        sources_json: str = "[]",
        tools_json: str = "[]",
        offline: bool = False,
    ) -> int:
        now = utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO chat_messages(session_id, persona, role, content, sources_json, tools_json, offline, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (session_id, persona, role, content, sources_json, tools_json, 1 if offline else 0, now),
            )
            return int(cur.lastrowid)

    def get_chat_messages(self, session_id: str = "default", limit: int = 40) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, session_id, persona, role, content, sources_json, tools_json, offline, created_at
                FROM chat_messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def clear_chat_messages(self, session_id: str = "default") -> int:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
            return int(cur.rowcount)

    def delete_file_record(self, path: str) -> int:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM files WHERE path = ?", (path,))
            return int(cur.rowcount)
