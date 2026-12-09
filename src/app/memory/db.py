"""SQLite layer for the MNEMOS memory store (the source of truth).

ChromaDB is treated purely as a rebuildable vector index; everything durable lives
here: memories, their metadata, full-text search (FTS5), and relationship links.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from app.memory.migrations import migrate

_INIT_LOCK = threading.Lock()
_INITIALIZED: set[str] = set()

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
  id             TEXT PRIMARY KEY,
  tenant         TEXT NOT NULL DEFAULT 'personal',
  namespace      TEXT NOT NULL DEFAULT 'default',
  text           TEXT NOT NULL,
  source         TEXT NOT NULL DEFAULT '',
  tags           TEXT NOT NULL DEFAULT '',
  metadata       TEXT NOT NULL DEFAULT '{}',
  importance     REAL NOT NULL DEFAULT 0.5,
  content_hash   TEXT NOT NULL,
  embedding_model TEXT,
  indexed        INTEGER NOT NULL DEFAULT 0,
  redacted       INTEGER NOT NULL DEFAULT 0,
  created_at     REAL NOT NULL,
  updated_at     REAL NOT NULL,
  last_accessed  REAL,
  access_count   INTEGER NOT NULL DEFAULT 0,
  deleted_at     REAL
);

CREATE INDEX IF NOT EXISTS idx_memories_scope  ON memories(tenant, namespace);
CREATE INDEX IF NOT EXISTS idx_memories_hash   ON memories(tenant, namespace, content_hash);
CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
CREATE INDEX IF NOT EXISTS idx_memories_deleted ON memories(deleted_at);
CREATE UNIQUE INDEX IF NOT EXISTS ux_memories_dedup
  ON memories(tenant, namespace, content_hash) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS memory_links (
  src_id     TEXT NOT NULL,
  dst_id     TEXT NOT NULL,
  relation   TEXT NOT NULL DEFAULT 'related',
  weight     REAL NOT NULL DEFAULT 1.0,
  tenant     TEXT NOT NULL DEFAULT 'personal',
  namespace  TEXT NOT NULL DEFAULT 'default',
  created_at REAL NOT NULL,
  PRIMARY KEY (src_id, dst_id, relation)
);
CREATE INDEX IF NOT EXISTS idx_links_src ON memory_links(src_id);
CREATE INDEX IF NOT EXISTS idx_links_dst ON memory_links(dst_id);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
  USING fts5(memory_id UNINDEXED, text, tags, tokenize='porter');
"""


def memory_db_path() -> Path:
    """Resolve the SQLite path (env override, else XDG data dir)."""
    explicit = os.environ.get("MNEMOS_MEMORY_DB")
    if explicit:
        return Path(explicit)
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(xdg) / "mnemos" / "memory.db"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or memory_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path | None = None) -> None:
    """Create schema once per path (FTS5 is best-effort)."""
    path = db_path or memory_db_path()
    key = str(path)
    with _INIT_LOCK:
        if key in _INITIALIZED:
            return
        conn = connect(path)
        try:
            conn.executescript(SCHEMA)
            try:
                conn.executescript(FTS_SCHEMA)
            except sqlite3.OperationalError:
                # FTS5 unavailable in this SQLite build; retrieval falls back to LIKE.
                pass
            migrate(conn)
        finally:
            conn.close()
        _INITIALIZED.add(key)


@contextmanager
def session(db_path: Path | None = None):
    """Transactional connection: commits on success, rolls back on error, closes."""
    path = db_path or memory_db_path()
    init_db(path)
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def has_fts(db_path: Path | None = None) -> bool:
    path = db_path or memory_db_path()
    init_db(path)
    with connect(path) as c:
        row = c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories_fts'"
        ).fetchone()
    return row is not None


def require_scope(tenant: str | None, namespace: str | None) -> tuple[str, str]:
    t = (tenant or "").strip()
    n = (namespace or "").strip()
    if not t:
        raise ValueError("tenant is required")
    if not n:
        raise ValueError("namespace is required")
    return t, n
