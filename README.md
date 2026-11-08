# mrChatAGent

mrChatAGent is a local, privacy-minded conversational agent project. It aims to help you ask questions in natural language and get useful, grounded answers — combining an LLM (via [Ollama](https://ollama.com/)) with local context such as your captured terminal history.

The long-term product vision (live web search + synthesized, source-cited answers) is described in [`docs/user_story.md`](docs/user_story.md). The intended system topology is in [`project_architecture.mermaid`](project_architecture.mermaid), [`storage_architecture.png`](storage_architecture.png), and [`docs/architecture.mermaid`](docs/architecture.mermaid).

## Current status

Early development (`v0.2.0`). Implemented today:

- **Backend (FastAPI)** — `POST /api/chat` streams responses over **SSE**; `GET /health` for liveness.
- **Ollama chat integration** — chat completions are streamed from a local Ollama model.
- **Terminal capture** — optional `bash`/`zsh` hooks record **successful** commands into a local SQLite DB (`terminal_commands`), deduplicated by normalized command with `last_used` / `use_count`.
- **Semantic retrieval (SQLite → ChromaDB)** — terminal commands can be embedded with an Ollama embedding model and indexed into **ChromaDB**; `GET /api/terminal/search` provides retrieval. Chat can use retrieved terminal history as grounded context for relevant questions (e.g., commit/history follow-ups).
- **Frontend** — a static chat UI (`frontend/`) that talks to the backend SSE API.

Not fully implemented yet (see architecture/docs): live web-search synthesis with citations, full ingestion/parsing engine (repos/markdown/bookmarks/docs/file watchers/AST), FTS5/BM25 hybrid fusion across all sources, full orchestration/reranking pipeline, CLI/global hotkey/desktop overlay.

## Repository layout

```text
backend/
  app/                  # FastAPI app, chat routes, config, capture, vector retrieval
  .env.example          # backend configuration template
  pyproject.toml
frontend/               # static chat UI (index.html, app.js, config.js)
docs/                   # product/design docs (user story, architecture, contracts, etc.)
project_architecture.mermaid
storage_architecture.png
LICENSE
README.md
```

## Tech stack

- **Python**: `>= 3.12`
- **Backend**: FastAPI, Uvicorn, Pydantic Settings, HTTPX
- **LLM/embeddings**: [Ollama](https://ollama.com/) (local) — chat model + embedding model
- **Storage**: SQLite (primary capture store), [ChromaDB](https://www.trychroma.com/) (vector index)
- **Frontend**: static HTML/CSS/JS

## Prerequisites

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/) (recommended for backend dependency management)
- [Ollama](https://ollama.com/) running locally
- A chat model pulled in Ollama (example): `ollama pull gemma3:1b`
- For semantic terminal search: an embedding model pulled (example): `ollama pull nomic-embed-text`

## Setup

From the repository root:

```bash
cd backend
uv sync
cp .env.example .env
# edit backend/.env as needed (OLLAMA_URL, OLLAMA_MODEL, etc.)
```

Key `backend/.env` settings (see [`backend/.env.example`](backend/.env.example)):

```env
OLLAMA_URL=http://127.0.0.1:11434
OLLAMA_MODEL=gemma3:1b
OLLAMA_EMBED_MODEL=nomic-embed-text
# CHROMA_DIR=~/.local/share/chatAgent/chroma
TERMINAL_SHELL=zsh   # bash | zsh (documents which capture hook to install)
```

## Run

### 1) Start the backend

From the repository root:

```bash
uv run --project backend uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000
```

Check: `curl http://127.0.0.1:8000/health`

### 2) Serve the frontend

Serve the frontend on a **different port** than the backend (backend defaults to `:8000`; [`frontend/config.js`](frontend/config.js) points to `http://127.0.0.1:8000`):

```bash
cd frontend
python3 -m http.server 5500
```

Open `http://localhost:5500`. Ensure `backend/.env` `CORS_ORIGINS` includes your frontend origin (`5500` is in the example).

## Terminal capture (optional)

Captures **successful** shell commands (no stdout/stderr) into SQLite and supports semantic retrieval.

- **zsh**: source [`backend/app/capture/hook_zshrc`](backend/app/capture/hook_zshrc) from `~/.zshrc`
- **bash**: source [`backend/app/capture/bash_hook.sh`](backend/app/capture/bash_hook.sh) from `~/.bashrc`

Initialize the capture DB:

```bash
python3 -m backend.app.capture.db init
```

See [`backend/app/capture/README.md`](backend/app/capture/README.md) for details, privacy notes, and troubleshooting.

## Semantic index (terminal history)

Index captured `terminal_commands` into ChromaDB (safe to re-run; upserts by normalized command). Not run in the shell hook to keep capture low-latency.

```bash
PYTHONPATH=/path/to/chatAgent python3 -m backend.app.capture.vector_index
# or: uv run --project backend python -m backend.app.capture.vector_index
```

Test retrieval:

```bash
curl "http://127.0.0.1:8000/api/terminal/search?q=git%20commit&n=5"
```

## Documentation

- [`docs/user_story.md`](docs/user_story.md) — product requirements and acceptance criteria
- [`docs/architecture.mermaid`](docs/architecture.mermaid) — target service topology
- [`project_architecture.mermaid`](project_architecture.mermaid) / [`storage_architecture.png`](storage_architecture.png) — project & storage architecture views
- [`docs/tech-choices.md`](docs/tech-choices.md), [`docs/services.md`](docs/services.md), [`docs/contracts.md`](docs/contracts.md), [`docs/external-deps.md`](docs/external-deps.md)

## Contributing

Read the docs above before making changes that affect product scope or architecture. Keep design docs in sync with structural changes. Backend code lives under `backend/`, frontend under `frontend/`.

## License

[MIT](LICENSE) © 2026 Tibin Sebastian
