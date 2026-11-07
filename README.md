# mrChatAgent

A personal conversational agent that answers complex questions in natural
language and returns concise, source-cited summaries synthesized from live web
search results.

The full product brief and acceptance criteria live in
[`docs/user_story.md`](docs/user_story.md). The intended service topology is
documented in [`docs/architecture.mermaid`](docs/architecture.mermaid).

## Status

Early development. The `backend/` and `frontend/` directories are placeholders
for future implementation. The design docs above are the source of truth for
what is being built.

## Tech Stack

- Python 3.12 (pinned via `.python-version`)
- Project metadata: `pyproject.toml` (`name = "mrchatagent"`,
  `requires-python = ">=3.12"`)
- No runtime dependencies are declared yet; add them to `pyproject.toml` as the
  project grows.

## Repository Layout

```
backend/        # Python backend (not yet implemented)
frontend/       # Frontend app (not yet implemented)
docs/           # Design docs
  user_story.md       # Product requirements and acceptance criteria
  architecture.mermaid # Target service topology
```

## Setup

Create and activate a virtual environment, then install the project in editable
mode:

```
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Runtime dependencies will be added to `pyproject.toml` as the backend grows.

## Configuration

Per-service secrets are stored in `.env` files (already gitignored):

- `backend/.env` for backend secrets (copy from [`backend/.env.example`](backend/.env.example))
- `frontend/.env` for frontend secrets

Never commit API keys. Anything sensitive belongs in these local files.

### Terminal capture shell

The optional terminal capture subsystem (`backend/app/capture`) uses shell-specific hooks. Set `TERMINAL_SHELL` in `backend/.env` (see [`backend/.env.example`](backend/.env.example)) to document your choice, then install the matching hook:

- **bash**: source [`backend/app/capture/bash_hook.sh`](backend/app/capture/bash_hook.sh) from `~/.bashrc`
- **zsh**: source [`backend/app/capture/hook_zshrc`](backend/app/capture/hook_zshrc) from `~/.zshrc`

See [`backend/app/capture/README.md`](backend/app/capture/README.md) for details.

## Architecture

The system is composed of an Orchestration Service, a Dialogue Management
Service, and a Web Search Service sitting behind an API Gateway.

The Orchestration Service is the brain: it formulates search queries from
dialogue context, calls the Web Search Service, stores and retrieves
intermediate data, and returns synthesized answers.

The Dialogue Management Service owns conversation state and handles follow-up
questions.

The Web Search Service is the only component that talks to external search
APIs; everything else stays behind it.

See `docs/architecture.mermaid` for the full diagram.

## Documentation

- `docs/user_story.md` — product requirements and acceptance criteria
- `docs/architecture.mermaid` — target service topology
- `CLAUDE.md` — guidance for Claude Code when working in this repository

## Contributing

Read `docs/user_story.md` and `docs/architecture.mermaid` before making changes
that affect product scope or service topology. Keep both files in sync with
any structural changes.

Match the layout the docs imply: backend code goes under `backend/`, frontend
code under `frontend/`. Avoid introducing a top-level `main.py`; wire entry
points under `backend/`.

## License

No license has been chosen yet.