"""Schema migrations for the MNEMOS memory store.

Migrations are explicit and idempotent. Both fresh and legacy databases follow the
same path: base tables are created first, then `migrate` adds v2 columns/tables/
indexes and records the version in `PRAGMA user_version`.
"""
from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 2

_MEMORY_COLUMNS: list[tuple[str, str]] = [
    ("kind", "TEXT NOT NULL DEFAULT 'semantic'"),
    ("role", "TEXT"),
    ("session_id", "TEXT"),
    ("turn_id", "TEXT"),
    ("episode_id", "TEXT"),
    ("source_id", "TEXT"),
    ("confidence", "REAL NOT NULL DEFAULT 1.0"),
    ("valid_from", "REAL"),
    ("valid_to", "REAL"),
    ("salience", "REAL"),
]

_EPISODES_DDL = """
CREATE TABLE IF NOT EXISTS episodes (
  id                TEXT PRIMARY KEY,
  tenant            TEXT NOT NULL DEFAULT 'personal',
  namespace         TEXT NOT NULL DEFAULT 'default',
  session_id        TEXT NOT NULL,
  started_at        REAL NOT NULL,
  ended_at          REAL,
  turn_count        INTEGER NOT NULL DEFAULT 0,
  summary_memory_id TEXT REFERENCES memories(id) ON DELETE SET NULL,
  metadata          TEXT NOT NULL DEFAULT '{}',
  deleted_at        REAL
)
"""

_SOURCES_DDL = """
CREATE TABLE IF NOT EXISTS ingestion_sources (
  id                TEXT PRIMARY KEY,
  tenant            TEXT NOT NULL DEFAULT 'personal',
  namespace         TEXT NOT NULL DEFAULT 'default',
  kind              TEXT NOT NULL,
  uri               TEXT NOT NULL,
  checksum          TEXT,
  last_ingested_at  REAL,
  status            TEXT NOT NULL DEFAULT 'ok',
  metadata          TEXT NOT NULL DEFAULT '{}',
  UNIQUE(tenant, namespace, kind, uri)
)
"""

_INDEX_DDL = [
    # One row per turn+role; blocks retry duplicates (role NULL-safe via expression).
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_memories_turn "
    "ON memories(tenant, namespace, turn_id, COALESCE(role, '')) "
    "WHERE turn_id IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_memories_kind ON memories(tenant, namespace, kind)",
    "CREATE INDEX IF NOT EXISTS ix_memories_session ON memories(tenant, namespace, session_id)",
    "CREATE INDEX IF NOT EXISTS ix_episodes_scope ON episodes(tenant, namespace, session_id)",
]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _ensure_column(conn: sqlite3.Connection, table: str, name: str, ddl: str) -> None:
    if name not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def _create_tables(conn: sqlite3.Connection) -> None:
    conn.execute(_EPISODES_DDL)
    conn.execute(_SOURCES_DDL)


def _create_indexes(conn: sqlite3.Connection) -> None:
    for ddl in _INDEX_DDL:
        conn.execute(ddl)


def migrate(conn: sqlite3.Connection) -> None:
    """Apply pending migrations. Safe to call repeatedly."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current >= SCHEMA_VERSION:
        return

    for name, ddl in _MEMORY_COLUMNS:
        _ensure_column(conn, "memories", name, ddl)
    _create_tables(conn)
    _create_indexes(conn)
    conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
    conn.commit()
