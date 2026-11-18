# Chat Agent (merged app)

LangGraph + FastAPI chat backend with **SSE** streaming, **MCP**-assisted retrieval, and a **React (Vite)** frontend.

## What’s in this repo

- **`app/`** — Main FastAPI app (LangGraph orchestration, Redis sessions/history, LLM gateway, MCP clients, terminal/vector helpers).
- **`frontend/`** — React UI (Vite). Dev server proxies `/api` to the backend.
- **`peek_redis.py`** — Debug helper to inspect encrypted session/history keys in Redis.

Legacy Streamlit UI was removed; the UI is the React app in `frontend/`.

## Requirements

- Python **3.12+**
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- Redis (used for sessions/message history)
- Optional but used by features:
  - **Ollama** if `LLM_PROVIDER=ollama` (and for terminal embeddings/indexing flows in `app/terminal`, `app/vector`)
  - Node.js (for `frontend/`)

## Quick start

### 1) Backend

From repo root (`/opt/chatbot`):

```bash
uv sync
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8006
```

API docs: `http://localhost:8006/docs`

### 2) Frontend (dev)

```bash
cd frontend
npm install
npm run dev
```

Vite default: `http://localhost:5173` (proxies `/api` → `http://localhost:8006`).

## API (current)

Base path: **`/api/v1/chatbot`** (no `root_path` prefix in the app).

| Method | Path | Notes |
|--------|------|-------|
| `GET` | `/api/v1/chatbot/` | Health |
| `POST` | `/api/v1/chatbot/chat` | **SSE** stream (`text/event-stream`). Body: `{ "message": "...", "session_id": "..." }` (optional). Events: `session`, `content`, `done`, `error` |
| `GET` | `/api/v1/chatbot/history/{session_id}` | Message history |
| `GET` | `/api/v1/chatbot/session/{session_id}` | Session info |
| `GET` | `/api/v1/chatbot/sessions` | List sessions |
| `DELETE` | `/api/v1/chatbot/session/{session_id}` | Delete session |

Language selection was removed; responses are generated in **English** by default prompts.

## LangGraph flow (nodes)

Defined in `app/graph.py`:

1. **`supervisor`** (`app/nodes/supervisor.py`) — routes to intent detection or ends if a response is already set.
2. **`intent_detect`** (`app/nodes/intent_detect.py`) — **LLM-inferred** intent (no fixed enum). Writes `detected_intent` / `intent_reason` into `TurnScope`.
3. **`mcp_retrieval`** (`app/nodes/mcp_retrieval_async.py`, uses `app.mcp_client`) — fetches context via MCP (intent-aware selection among terminal/websearch/filesystem hints), stores in `TurnScope.retrieved_context`.
4. **`generate_response`** (`app/nodes/response_generation.py`) — calls `app.services.chat_service` (LLM gateway) with history + retrieved context; sets final response.

There is also a sync wrapper `app/nodes/mcp_retrieval.py` (`mcp_retrieval_node`) for non-async graph contexts; the active async node is registered as `mcp_retrieval_node_async` in the graph.

## MCP servers (stdio)

Launched as subprocesses by `app/mcp_client.py` (default config in code):

- **terminal-mcp** (`app/mcp_servers/terminal_mcp/server.py`) — searches terminal history (SQLite + Chroma under `app.vector` / `app.terminal` helpers).
- **filesystem-mcp** (`app/mcp_servers/filesystem_mcp/server.py`) — `read_file`, `list_dir` with allowed roots (default `/opt/chatbot`; override `FS_MCP_ROOTS`).
- **websearch-mcp** (`app/mcp_servers/websearch_mcp/server.py`) — web search via `ddgs`.

`retrieve_context_via_mcp` uses the inferred intent to bias which sources are queried (heuristic keywords); if uncertain it may query terminal + websearch.

## LLM gateway

`app/llm/gateway.py` supports **OpenAI** or **Ollama** (via env/YAML settings in `app/config`).

Common env vars (see `app/config/settings.py` / your env files):

- `LLM_PROVIDER` (`openai` | `ollama`) or set in YAML `llm.provider`
- OpenAI: `OPENAI_API_KEY`, `OPENAI_MODEL` (or `llm.model` in YAML)
- Ollama: `OLLAMA_BASE_URL` / `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`

## Configuration

- YAML: `app/config/config.yaml` (+ env-specific files under `app/config/envs/` as used by `Settings.load_settings()`).
- Redis, session, and app settings are read from that config plus environment/aliases (see `app/config/settings.py`).

## Terminal capture & indexing (optional)

Code lives in `app/terminal/` and `app/vector/`. Typical paths (respecting `XDG_DATA_HOME`, `CHATAGENT_DB`, `CHROMA_DIR`):

- SQLite capture DB: `~/.local/share/chatAgent/capture.db`
- Chroma directory: `~/.local/share/chatAgent/chroma`

Indexing example (if you use the vector flow):

```bash
uv run python -m app.terminal.vector_index
```

## Debugging Redis

```bash
uv run python peek_redis.py
uv run python peek_redis.py <session_id>
```

Uses settings from `app.config.settings` (host/port/password/db, tenant/env for key patterns).

## Frontend build

```bash
cd frontend
npm install
npm run build
npm run preview
```

## Notes

- Intents are **not** a fixed enum: the model proposes a short `snake_case` label each turn (stored as `detected_intent`).
- The old `POST` non-stream chat contract was replaced by **SSE** on `POST /api/v1/chatbot/chat`.
