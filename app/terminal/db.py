"""SQLite primary store for the terminal capture engine. Run `python -m app.terminal.db init` once.

Early-stage schema: successful commands are upserted into terminal_commands (dedup by
normalized command, last-used + use_count). Re-running init applies schema.sql.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

_XDG = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
_explicit = os.environ.get("MNEMOS_DB") or os.environ.get("CHATAGENT_DB")
_default_new = Path(_XDG) / "mnemos" / "capture.db"
_legacy = Path(_XDG) / "chatAgent" / "capture.db"
DB_PATH = Path(_explicit) if _explicit else (_legacy if (not _default_new.exists() and _legacy.exists()) else _default_new)
SCHEMA = Path(__file__).parent / "schema.sql"


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")   # concurrent writers from async shell hooks
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> Path:
    with connect() as c:
        c.executescript(SCHEMA.read_text())
    return DB_PATH


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] != "init":
        print("usage: python -m backend.app.capture.db init", file=sys.stderr)
        sys.exit(2)
    print(f"capture db ready: {init_db()}")
