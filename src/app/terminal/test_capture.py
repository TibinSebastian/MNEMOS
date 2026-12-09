"""Roundtrip checks for capture recording (early-stage policy).

Run: python -m app.terminal.test_capture

Policy: record only successful commands (exit 0), filter noise like `clear`,
dedup by normalized command (global) with last-used/use_count updates.
"""
from __future__ import annotations

import importlib
import os
import sqlite3
import tempfile
from pathlib import Path


def _base_env(**over: str) -> dict[str, str]:
    env = {
        "CHATAGENT_CMD": "ls -la",
        "CHATAGENT_CWD": "/tmp",
        "CHATAGENT_EXIT": "0",
        "CHATAGENT_START": "1730000000.123",
        "CHATAGENT_END": "1730000000.456",
        "CHATAGENT_REPO": "",
        "CHATAGENT_SID": "test-session",
        "CHATAGENT_SHELL": "zsh",
    }
    env.update(over)
    return env


def _fetch_one(db_path: Path, sql: str, params: tuple = ()) -> tuple | None:
    with sqlite3.connect(db_path) as c:
        return c.execute(sql, params).fetchone()


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.pop("CHATAGENT_DB", None)
        os.environ["MNEMOS_DB"] = str(Path(tmp) / "capture.db")
        # Reload modules so DB_PATH picks up the env override.
        from . import db as db_mod

        importlib.reload(db_mod)
        from . import record as rec_mod

        importlib.reload(rec_mod)

        db_mod.init_db()

        # 1) Successful command is recorded.
        os.environ.update(_base_env())
        rec_mod.record_from_env()
        row = _fetch_one(
            db_mod.DB_PATH,
            "SELECT cmd,cmd_norm,cwd,exit_code,first_ts,last_ts,git_repo,session_id,shell,use_count "
            "FROM terminal_commands",
        )
        assert row == (
            "ls -la",
            "ls -la",
            "/tmp",
            0,
            1730000000.123,
            1730000000.456,
            None,
            "test-session",
            "zsh",
            1,
        ), row

        # 2) Repeated same command (normalized) updates last used/count, not a new row.
        os.environ.update(
            _base_env(
                CHATAGENT_CMD="ls   -la",
                CHATAGENT_CWD="/var",
                CHATAGENT_START="1730000010.000",
                CHATAGENT_END="1730000011.000",
                CHATAGENT_REPO="/repo",
                CHATAGENT_SID="session-2",
            )
        )
        rec_mod.record_from_env()
        count = _fetch_one(db_mod.DB_PATH, "SELECT COUNT(*) FROM terminal_commands")
        assert count == (1,), count
        row = _fetch_one(
            db_mod.DB_PATH,
            "SELECT cmd,cmd_norm,cwd,last_ts,git_repo,session_id,use_count FROM terminal_commands",
        )
        assert row == ("ls   -la", "ls -la", "/var", 1730000011.0, "/repo", "session-2", 2), row

        # 3) Failed command is ignored.
        os.environ.update(_base_env(CHATAGENT_CMD="make build", CHATAGENT_EXIT="2"))
        rec_mod.record_from_env()
        make = _fetch_one(
            db_mod.DB_PATH,
            "SELECT 1 FROM terminal_commands WHERE cmd_norm='make build'",
        )
        assert make is None, make

        # 4) clear/noise variants are ignored.
        for cmd in ("clear", "CLEAR", "  clear  ", "\tclear"):
            os.environ.update(_base_env(CHATAGENT_CMD=cmd))
            rec_mod.record_from_env()
        clear = _fetch_one(
            db_mod.DB_PATH,
            "SELECT 1 FROM terminal_commands WHERE cmd_norm='clear'",
        )
        assert clear is None, clear

        # 5) MNEMOS_CAPTURE_IGNORE glob patterns skip matching commands.
        os.environ["MNEMOS_CAPTURE_IGNORE"] = "curl*/api/terminal/*|wget*"
        importlib.reload(rec_mod)
        for cmd in (
            "curl http://127.0.0.1:8000/api/terminal/search?q=foo",
            "wget https://example.com/file",
        ):
            os.environ.update(_base_env(CHATAGENT_CMD=cmd))
            rec_mod.record_from_env()
        n_curl = _fetch_one(
            db_mod.DB_PATH,
            "SELECT COUNT(*) FROM terminal_commands WHERE cmd LIKE 'curl%' OR cmd LIKE 'wget%'",
        )
        assert n_curl == (0,), n_curl
        os.environ.pop("MNEMOS_CAPTURE_IGNORE", None)

        print("ok")


if __name__ == "__main__":
    main()
