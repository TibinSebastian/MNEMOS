-- Successful command summary (early-stage). Repeated commands upsert: last used + count.
-- Other streams (script, git, file, browser) get their own tables later.
DROP TABLE IF EXISTS terminal_events;

CREATE TABLE IF NOT EXISTS terminal_commands (
  id         INTEGER PRIMARY KEY,
  cmd        TEXT    NOT NULL,   -- latest raw command text
  cmd_norm   TEXT    NOT NULL,   -- normalized dedup key (global): " ".join(cmd.split())
  cwd        TEXT    NOT NULL,   -- latest cwd
  exit_code  INTEGER NOT NULL,   -- policy stores only successful commands (0)
  first_ts   REAL    NOT NULL,   -- first seen
  last_ts    REAL    NOT NULL,   -- last used
  git_repo   TEXT,               -- toplevel path, NULL if not in a repo
  session_id TEXT    NOT NULL,   -- latest shell session
  shell      TEXT    NOT NULL,   -- e.g. bash, zsh
  use_count  INTEGER NOT NULL DEFAULT 1,
  UNIQUE(cmd_norm)
);
CREATE INDEX IF NOT EXISTS idx_terminal_commands_last ON terminal_commands(last_ts);
CREATE INDEX IF NOT EXISTS idx_terminal_commands_repo ON terminal_commands(git_repo);
-- ponytail: no FTS5 virtual table yet. Add when the hybrid retrieval layer lands.
