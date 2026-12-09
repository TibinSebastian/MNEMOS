# Terminal capture (`app/terminal`)

Records **successful** terminal commands to a local SQLite database, deduplicated by normalized command (global). Repeated commands **update the existing row** (`last_ts` / "last used", `use_count`, latest context) instead of inserting duplicates.

## What is captured

- **Policy (early stage):** only `exit_code == 0`. Filtered noise: `clear` (normalized, case-insensitive, including whitespace/tab variants).
- **Stored fields** (`terminal_commands`): `cmd` (latest raw), `cmd_norm`, `cwd`, `exit_code`, `first_ts`, `last_ts`, `git_repo`, `session_id`, `shell`, `use_count`.
- **Not captured:** stdout/stderr, failed commands, filtered noise.

## Storage

- Default DB path: `${XDG_DATA_HOME:-~/.local/share}/mnemos/capture.db`
- Legacy fallback (read): `${XDG_DATA_HOME:-~/.local/share}/chatAgent/capture.db`
- Override with: `MNEMOS_DB=/path/to/capture.db` (or legacy `CHATAGENT_DB`)
- Init/schema: `python3 -m app.terminal.db init` (applies [`schema.sql`](schema.sql)).

## Shell hooks

Choose the hook that matches your interactive shell. Hooks are **not interchangeable**. They skip failures/`clear` before spawning Python when practical, and run the recorder in a disowned background job so they never block your prompt or print job-control noise.

| Shell | Hook file | Source from | Install |
|---|---|---|---|
| bash | [`bash_hook.sh`](bash_hook.sh) | `~/.bashrc` | `python3 -m app.terminal.db init`<br>`echo "source $(pwd)/app/terminal/bash_hook.sh" >> ~/.bashrc` |
| zsh  | [`hook_zshrc`](hook_zshrc) (also [`zsh_hook.zsh`](zsh_hook.zsh)) | `~/.zshrc` | `python3 -m app.terminal.db init`<br>`echo "source $(pwd)/app/terminal/hook_zshrc" >> ~/.zshrc`<br>`source ~/.zshrc` |

> Run `echo "source $(pwd)/..."` from the repository root so the path is absolute. If you move the repo, update the `source ...` line in your rc file.
> **After editing hook files**, run `source ~/.zshrc` / open a new terminal so the updated functions load.

## Inspect

```zsh
sqlite3 ~/.local/share/mnemos/capture.db   "select cmd, use_count, datetime(last_ts,'unixepoch','localtime') as last_used, cwd, shell from terminal_commands order by last_ts desc limit 15;"
```

## Semantic index (SQLite → ChromaDB)

`terminal_commands` is the **primary structured store (SQLite)**. Successful commands can be embedded and upserted into **ChromaDB** for semantic retrieval.

```zsh
uv sync
ollama pull nomic-embed-text
uv run python -m app.terminal.vector_index
```

- Embeddings use Ollama `POST /api/embed` (`OLLAMA_URL`, `OLLAMA_EMBED_MODEL`).
- Chroma persists under `${XDG_DATA_HOME:-~/.local/share}/mnemos/chroma` (legacy fallback: `chatAgent/chroma`; override `CHROMA_DIR`).
- Indexing is **not** run in the shell hook hot path (keeps capture low-latency).

## Notes

- Hooks export `MNEMOS_SESSION` and call `python3 -m app.terminal.record` in the background; they add the repo root to `PYTHONPATH` based on their own location.
- Recording failures are swallowed so they never break your shell/prompt.
- `MNEMOS_CAPTURE_IGNORE` (or legacy `CHATAGENT_CAPTURE_IGNORE`) can hold pipe-separated globs to skip matching commands.
- Dedup scope is currently **global** on `cmd_norm = " ".join(cmd.split())`.
