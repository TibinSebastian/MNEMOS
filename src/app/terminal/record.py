"""Upsert one successful command per invocation.

Called from shell hooks with event data in env vars. Policy (early stage):
- record only exit_code == 0
- ignore normalized noise commands (e.g. clear)
- ignore commands matching any glob in $MNEMOS_CAPTURE_IGNORE (or legacy $CHATAGENT_CAPTURE_IGNORE)
  (pipe-separated; case-insensitive against cmd_norm). Example:
    MNEMOS_CAPTURE_IGNORE='curl*/api/terminal/*|curl*127.0.0.1*'
- same normalized command (global) updates last_ts/use_count/latest context
"""
from __future__ import annotations

import fnmatch
import os
import sys

from .db import DB_PATH, connect, init_db
from app.memory.redact import redact

IGNORE_CMDS = {"clear"}
IGNORE_PATTERNS = tuple(
    p.strip().lower()
    for p in (os.environ.get("MNEMOS_CAPTURE_IGNORE") or os.environ.get("CHATAGENT_CAPTURE_IGNORE") or "").split("|")
    if p.strip()
)


def _matches_ignore(cmd_norm: str) -> bool:
    low = cmd_norm.lower()
    return any(fnmatch.fnmatchcase(low, p) for p in IGNORE_PATTERNS)


def _normalize_cmd(cmd: str) -> str:
    # Collapse all whitespace (including tabs/newlines) for a stable dedup key.
    return " ".join(cmd.split())


def record_from_env() -> None:
    exit_code = int(os.environ["CHATAGENT_EXIT"])
    if exit_code != 0:
        return

    cmd = redact(os.environ["CHATAGENT_CMD"])
    cmd_norm = _normalize_cmd(cmd)
    if not cmd_norm or cmd_norm.lower() in IGNORE_CMDS or _matches_ignore(cmd_norm):
        return

    cwd = os.environ["CHATAGENT_CWD"]
    start_ts = float(os.environ["CHATAGENT_START"])
    end_ts = float(os.environ["CHATAGENT_END"])
    git_repo = os.environ.get("CHATAGENT_REPO") or None
    session_id = os.environ["CHATAGENT_SID"]
    shell = os.environ.get("CHATAGENT_SHELL") or "unknown"

    if not DB_PATH.exists():
        init_db()

    sql = """
        INSERT INTO terminal_commands(
          cmd, cmd_norm, cwd, exit_code, first_ts, last_ts, git_repo, session_id, shell, use_count
        ) VALUES (?,?,?,?,?,?,?,?,?,1)
        ON CONFLICT(cmd_norm) DO UPDATE SET
          cmd=excluded.cmd,
          cwd=excluded.cwd,
          exit_code=excluded.exit_code,
          last_ts=excluded.last_ts,
          git_repo=excluded.git_repo,
          session_id=excluded.session_id,
          shell=excluded.shell,
          use_count=terminal_commands.use_count+1
        """
    params = (cmd, cmd_norm, cwd, exit_code, start_ts, end_ts, git_repo, session_id, shell)
    with connect() as c:
        try:
            c.execute(sql, params)
        except Exception as e:
            # Early-dev migration: existing DB may predate terminal_commands schema.
            if "no such table" in str(e).lower():
                init_db()
                c.execute(sql, params)
            else:
                raise


if __name__ == "__main__":
    try:
        record_from_env()
    except Exception as e:                       # never break the user's shell
        print(f"mnemos capture: {e}", file=sys.stderr)
