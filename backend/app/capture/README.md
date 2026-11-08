# Terminal capture (`backend/app/capture`)

Records **successful** terminal commands to a local SQLite database, deduplicated by normalized command (global). Repeated commands **update the existing row** (`last_ts` / "last used", `use_count`, latest context) instead of inserting duplicates.

## What is captured

- **Policy (early stage):** only `exit_code == 0`. Filtered noise: `clear` (normalized, case-insensitive, including whitespace/tab variants).
- **Stored fields** (`terminal_commands`): `cmd` (latest raw), `cmd_norm`, `cwd`, `exit_code`, `first_ts`, `last_ts`, `git_repo`, `session_id`, `shell`, `use_count`.
- **Not captured:** stdout/stderr, failed commands, filtered noise.

## Storage

- Default DB path: `${XDG_DATA_HOME:-~/.local/share}/chatAgent/capture.db`
- Override with: `CHATAGENT_DB=/path/to/capture.db`
- Init/schema: `python3 -m backend.app.capture.db init` (applies [`schema.sql`](schema.sql); early-stage schema **drops/replaces** the old `terminal_events` table with `terminal_commands`).

## Shell hooks

Choose the hook that matches your interactive shell. Hooks are **not interchangeable**. They skip failures/`clear` before spawning Python when practical, and run the recorder in a disowned background job so they never block your prompt or print job-control noise.

| Shell | Hook file | Source from | Install |
|---|---|---|---|
| bash | [`bash_hook.sh`](bash_hook.sh) | `~/.bashrc` | `python3 -m backend.app.capture.db init`<br>`echo "source $(pwd)/backend/app/capture/bash_hook.sh" >> ~/.bashrc` |
| zsh  | [`hook_zshrc`](hook_zshrc) (also [`zsh_hook.zsh`](zsh_hook.zsh)) | `~/.zshrc` | `python3 -m backend.app.capture.db init`<br>`echo "source $(pwd)/backend/app/capture/hook_zshrc" >> ~/.zshrc`<br>`source ~/.zshrc` |

> Run `echo "source $(pwd)/..."` from the repository root so the path is absolute. If you move the repo, update the `source ...` line in your rc file.
> **After editing hook files**, run `source ~/.zshrc` / open a new terminal so the updated functions load.

## Inspect

```zsh
sqlite3 ~/.local/share/chatAgent/capture.db \
  "select cmd, use_count, datetime(last_ts,'unixepoch','localtime') as last_used, cwd, shell from terminal_commands order by last_ts desc limit 15;"
```

## Semantic index (SQLite → ChromaDB, per architecture)

`terminal_commands` is the **primary structured store (SQLite)**. Successful commands can be embedded and upserted into **ChromaDB** for semantic retrieval (so the orchestration/LLM layer can query relevant past commands “based on need”).

```zsh
# install deps (adds chromadb) if needed
uv sync --project backend
# pull an embedding-capable Ollama model
ollama pull nomic-embed-text
# index terminal_commands into ChromaDB (safe to re-run; upserts by cmd_norm)
PYTHONPATH=/path/to/repo python3 -m backend.app.capture.vector_index
# or: uv run --project backend python -m backend.app.capture.vector_index
```

- Embeddings use Ollama `POST /api/embed` (`OLLAMA_URL`, `OLLAMA_EMBED_MODEL` in [`backend/.env.example`](../../.env.example)).
- Chroma persists under `${XDG_DATA_HOME:-~/.local/share}/chatAgent/chroma` (override `CHROMA_DIR`).
- Retrieval endpoint (when backend is running): `GET /api/terminal/search?q=<query>&n=8`.
- Indexing is **not** run in the shell hook hot path (keeps capture low-latency). Re-run the index command after new commands accumulate, or wire a scheduled/batch ingestion step later.

## Notes

- Hooks export `CHATAGENT_SHELL` and call `python3 -m backend.app.capture.record` in the background; they add the repo root to `PYTHONPATH` based on their own location. `python3` is used for low-latency (stdlib-only recorder); `uv` remains for project/dependency management.
- Recording failures are swallowed so they never break your shell/prompt.
- `TERMINAL_SHELL` in [`backend/.env.example`](../../.env.example) documents the intended shell choice for capture/setup; hooks are installed by sourcing the matching file in your rc.
- Dedup scope is currently **global** on `cmd_norm = " ".join(cmd.split())`.
