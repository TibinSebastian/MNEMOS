"""Script-based tests for schema migrations (no pytest).

Run: python -m app.memory.test_migrations
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from app.memory import db
from app.memory.migrations import SCHEMA_VERSION, migrate

NEW_MEMORY_COLUMNS = {
    "kind",
    "role",
    "session_id",
    "turn_id",
    "episode_id",
    "source_id",
    "confidence",
    "valid_from",
    "valid_to",
    "salience",
}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _objects(conn: sqlite3.Connection, kind: str) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))
    return {row[0] for row in rows}


def _insert_memory(
    conn: sqlite3.Connection,
    memory_id: str,
    content_hash: str,
    *,
    kind: str = "episodic",
    turn_id: str | None = None,
    role: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO memories("
        "id, tenant, namespace, text, content_hash, kind, turn_id, role, "
        "created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            memory_id,
            "personal",
            "default",
            "turn text",
            content_hash,
            kind,
            turn_id,
            role,
            1.0,
            1.0,
        ),
    )


def test_fresh_database(tmp: Path) -> None:
    path = tmp / "fresh.db"
    db.init_db(path)
    conn = db.connect(path)
    try:
        columns = _columns(conn, "memories")
        missing = NEW_MEMORY_COLUMNS - columns
        assert not missing, f"missing columns: {sorted(missing)}"

        tables = _objects(conn, "table")
        assert "episodes" in tables
        assert "ingestion_sources" in tables

        indexes = _objects(conn, "index")
        assert "ux_memories_turn" in indexes

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION, version
    finally:
        conn.close()


def test_legacy_upgrade(tmp: Path) -> None:
    path = tmp / "legacy.db"
    legacy = db.connect(path)
    try:
        legacy.executescript(db.SCHEMA)
        legacy.execute(
            "INSERT INTO memories("
            "id, tenant, namespace, text, content_hash, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("old1", "personal", "default", "legacy text", "hash-old", 1.0, 2.0),
        )
        legacy.commit()
    finally:
        legacy.close()

    db.init_db(path)

    conn = db.connect(path)
    try:
        row = conn.execute(
            "SELECT text, kind, confidence, role, turn_id, session_id, "
            "episode_id, source_id, salience, valid_from, valid_to "
            "FROM memories WHERE id = 'old1'"
        ).fetchone()
        assert row is not None
        assert row["text"] == "legacy text"
        assert row["kind"] == "semantic"
        assert row["confidence"] == 1.0
        assert row["role"] is None
        assert row["turn_id"] is None
        assert row["session_id"] is None
        assert row["episode_id"] is None
        assert row["source_id"] is None
        assert row["salience"] is None
        assert row["valid_from"] is None
        assert row["valid_to"] is None

        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION, version
    finally:
        conn.close()


def test_turn_uniqueness(tmp: Path) -> None:
    path = tmp / "unique.db"
    db.init_db(path)
    conn = db.connect(path)
    try:
        _insert_memory(conn, "u1", "hash-u1", turn_id="turn-1", role="user")
        _insert_memory(conn, "a1", "hash-a1", turn_id="turn-1", role="assistant")
        conn.commit()

        try:
            _insert_memory(conn, "a2", "hash-a2", turn_id="turn-1", role="assistant")
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
        else:
            raise AssertionError("duplicate turn/role was accepted")
    finally:
        conn.close()


def test_migrate_idempotent(tmp: Path) -> None:
    path = tmp / "idempotent.db"
    db.init_db(path)
    conn = db.connect(path)
    try:
        migrate(conn)
        migrate(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION, version
    finally:
        conn.close()


def test_episode_foreign_key(tmp: Path) -> None:
    path = tmp / "fk.db"
    db.init_db(path)
    conn = db.connect(path)
    try:
        try:
            conn.execute(
                "INSERT INTO episodes("
                "id, tenant, namespace, session_id, started_at, summary_memory_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("ep1", "personal", "default", "sess-1", 1.0, "missing-memory"),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
        else:
            raise AssertionError("missing summary_memory_id FK was accepted")
    finally:
        conn.close()


def main() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        test_fresh_database(tmp)
        test_legacy_upgrade(tmp)
        test_turn_uniqueness(tmp)
        test_migrate_idempotent(tmp)
        test_episode_foreign_key(tmp)
    print("ok")


if __name__ == "__main__":
    main()
