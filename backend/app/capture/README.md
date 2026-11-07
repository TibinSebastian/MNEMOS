# Terminal capture (`backend/app/capture`)

Records terminal command events to a local SQLite database for later analysis/retrieval.

## What is captured

Per command: `cmd`, `cwd`, `exit_code`, `start_ts`, `end_ts`, `git_repo`, `session_id`.

**Not captured:** stdout/stderr (PTY tapping + privacy filtering is a later stream).

## Storage

- Default DB path: `${XDG_DATA_HOME:-~/.local/share}/chatAgent/capture.db`
- Override with: `CHATAGENT_DB=/path/to/capture.db`
- Init/schema: `python3 -m backend.app.capture.db init` (creates DB and applies [`schema.sql`](schema.sql))

## Shell hooks

Choose the hook that matches your interactive shell. The hooks are **not interchangeable** (bash and zsh use different hook mechanisms).

| Shell | Hook file | Source from | Install |
|---|---|---|---|
| bash | [`bash_hook.sh`](bash_hook.sh) | `~/.bashrc` | `python3 -m backend.app.capture.db init`<br>`echo "source $(pwd)/backend/app/capture/bash_hook.sh" >> ~/.bashrc` |
| zsh  | [`hook_zshrc`](hook_zshrc) (also [`zsh_hook.zsh`](zsh_hook.zsh)) | `~/.zshrc` | `python3 -m backend.app.capture.db init`<br>`echo "source $(pwd)/backend/app/capture/hook_zshrc" >> ~/.zshrc`<br>`source ~/.zshrc` |

> Run the `echo "source $(pwd)/..."` command from the repository root so the path is absolute. If you move the repo, update the `source ...` line in your rc file.

## Notes

- Hooks call `python3 -m backend.app.capture.record` in the background; they must be able to import `backend.app.capture.*`. The hooks add the repo root to `PYTHONPATH` based on their own location.
- Recording failures are swallowed so they never break your shell/prompt.
- `TERMINAL_SHELL` in [`backend/.env.example`](../../.env.example) documents the intended shell choice for capture/setup workflows; the capture hooks themselves are installed by sourcing the matching hook file in your shell rc.
