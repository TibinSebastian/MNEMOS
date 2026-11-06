"""Roundtrip check: env-driven record() lands a row with correct types. Run: python -m backend.app.capture.test_capture"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["CHATAGENT_DB"] = str(Path(tmp) / "capture.db")
        # Reload the module so DB_PATH picks up the env override.
        import importlib
        from . import db as db_mod
        importlib.reload(db_mod)
        from . import record as rec_mod
        importlib.reload(rec_mod)

        db_mod.init_db()

        os.environ.update({
            "CHATAGENT_CMD":   "ls -la",
            "CHATAGENT_CWD":   "/tmp",
            "CHATAGENT_EXIT":  "0",
            "CHATAGENT_START": "1730000000.123",
            "CHATAGENT_END":   "1730000000.456",
            "CHATAGENT_REPO":  "",                 # empty means not-in-repo → NULL
            "CHATAGENT_SID":   "test-session",
        })
        rec_mod.record_from_env()

        with sqlite3.connect(db_mod.DB_PATH) as c:
            row = c.execute(
                "SELECT cmd,cwd,exit_code,start_ts,end_ts,git_repo,session_id "
                "FROM terminal_events"
            ).fetchone()

        assert row == ("ls -la", "/tmp", 0, 1730000000.123, 1730000000.456, None, "test-session"), row
        print("ok")


if __name__ == "__main__":
    main()
