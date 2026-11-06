-- Terminal activity stream. Other streams (script, git, file, browser) get their own tables later.
CREATE TABLE IF NOT EXISTS terminal_events (
  id         INTEGER PRIMARY KEY,
  cmd        TEXT    NOT NULL,
  cwd        TEXT    NOT NULL,
  exit_code  INTEGER NOT NULL,
  start_ts   REAL    NOT NULL,   -- unix epoch seconds, fractional
  end_ts     REAL    NOT NULL,
  git_repo   TEXT,               -- toplevel path, NULL if not in a repo
  session_id TEXT    NOT NULL,   -- groups commands from one shell session
  shell      TEXT    NOT NULL DEFAULT 'bash'
);
CREATE INDEX IF NOT EXISTS idx_terminal_events_start ON terminal_events(start_ts);
CREATE INDEX IF NOT EXISTS idx_terminal_events_cwd   ON terminal_events(cwd);
CREATE INDEX IF NOT EXISTS idx_terminal_events_repo  ON terminal_events(git_repo);
-- ponytail: no FTS5 virtual table yet. Add when the hybrid retrieval layer lands.
