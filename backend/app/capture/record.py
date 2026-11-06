"""One insert per invocation. Called from the bash hook with event data in env vars."""
from __future__ import annotations

import os
import sys

from .db import DB_PATH, connect, init_db


def record_from_env() -> None:
    if not DB_PATH.exists():
        init_db()
    with connect() as c:
        c.execute(
            "INSERT INTO terminal_events(cmd,cwd,exit_code,start_ts,end_ts,git_repo,session_id) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                os.environ["CHATAGENT_CMD"],
                os.environ["CHATAGENT_CWD"],
                int(os.environ["CHATAGENT_EXIT"]),
                float(os.environ["CHATAGENT_START"]),
                float(os.environ["CHATAGENT_END"]),
                os.environ.get("CHATAGENT_REPO") or None,
                os.environ["CHATAGENT_SID"],
            ),
        )


if __name__ == "__main__":
    try:
        record_from_env()
    except Exception as e:                       # never break the user's shell
        print(f"chatAgent capture: {e}", file=sys.stderr)
