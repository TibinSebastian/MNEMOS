# MNEMOS

**Memory Network for Enrichment, Management, Orchestration and Synthesis**

*Building a connected, evolving memory system that captures, enriches, organizes and orchestrates knowledge into intelligence.*

MNEMOS is the system. RAG, web scraping, command tracking, PDF knowledge, agent workflows and synthesis are its subsystems.

## Identity

- **M — Memory**: Captures commands, scripts, documents, knowledge and context.
- **N — Network**: Connects information across sources, tools, workflows and knowledge domains.
- **E — Enrichment**: Augments stored knowledge with external information, web sources and contextual insights.
- **M — Management**: Organizes, indexes, tracks and maintains the knowledge and activity.
- **O — Orchestration**: Coordinates agents, tools, workflows and decision-making through LangGraph.
- **S — Synthesis**: Combines fragmented knowledge into actionable answers, summaries, insights and reasoning.

## Architecture direction

- **Memory** → SQLite, Chroma, activity tracking, episodic memory
- **Network** → Relationships between commands, documents, projects, concepts and tools
- **Enrichment** → Web search, scraping, PDF ingestion, external knowledge
- **Management** → Memory lifecycle, indexing, deduplication, policies and permissions
- **Orchestration** → LangGraph agents, tool routing, workflows and execution control
- **Synthesis** → Retrieval, reasoning, summaries, recommendations and context assembly

## What’s in this repo

- **`app/`** — FastAPI + LangGraph backend (orchestration, Redis sessions/history, LLM gateway, MCP clients, terminal/vector helpers).
- **`frontend/`** — React UI (Vite). Dev server proxies `/api` to the backend.
- **`peek_redis.py`** — Debug helper to inspect encrypted session/history keys in Redis.

## Requirements

- Python **3.12+**
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- Redis (sessions/message history)
- Optional:
  - **Ollama** if `LLM_PROVIDER=ollama` (and for terminal embeddings/indexing flows in `app/terminal`, `app/vector`)
  - Node.js (for `frontend/`)

## Quick start

### 1) Backend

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

Base path: **`/api/v1/chatbot`**.

| Method | Path | Notes |
|--------|------|-------|
| `GET` | `/api/v1/chatbot/` | Health |
| `POST` | `/api/v1/chatbot/chat` | **SSE** stream (`text/event-stream`). Body: `{ "message": "...", "session_id": "..." }` (optional). Events: `session`, `content`, `done`, `error` |
| `GET` | `/api/v1/chatbot/history/{session_id}` | Message history |
| `GET` | `/api/v1/chatbot/session/{session_id}` | Session info |
| `GET` | `/api/v1/chatbot/sessions` | List sessions |
| `DELETE` | `/api/v1/chatbot/session/{session_id}` | Delete session |

## LangGraph flow

Defined in `app/graph.py`:

1. **`supervisor`** (`app/nodes/supervisor.py`) — routes to intent detection or ends if a response is already set.
2. **`intent_detect`** (`app/nodes/intent_detect.py`) — LLM-inferred intent (no fixed enum). Writes `detected_intent` / `intent_reason` into `TurnScope`.
3. **`mcp_retrieval`** (`app/nodes/mcp_retrieval_async.py`) — fetches context via MCP (intent-aware selection), stores in `TurnScope.retrieved_context`.
4. **`generate_response`** (`app/nodes/response_generation.py`) — generates final response via LLM gateway with history + retrieved context.

## MCP servers (stdio)

Launched as subprocesses by `app/mcp_client.py`:

- **terminal-mcp** (`app/mcp_servers/terminal_mcp/server.py`) — searches terminal history (SQLite + Chroma).
- **filesystem-mcp** (`app/mcp_servers/filesystem_mcp/server.py`) — `read_file`, `list_dir` with allowed roots (default `/opt/chatbot`; override `FS_MCP_ROOTS`).
- **websearch-mcp** (`app/mcp_servers/websearch_mcp/server.py`) — web search via `ddgs`.

## LLM gateway

`app/llm/gateway.py` supports **OpenAI** or **Ollama** (via env/YAML settings in `app/config`).

Common env vars:

- `LLM_PROVIDER` (`openai` | `ollama`) or YAML `llm.provider`
- OpenAI: `OPENAI_API_KEY`, `OPENAI_MODEL`
- Ollama: `OLLAMA_BASE_URL` / `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`

## Configuration

- YAML: `app/config/config.yaml` (+ env-specific files under `app/config/envs/` as used by `Settings.load_settings()`).
- Redis, session, and app settings are read from config plus environment/aliases (see `app/config/settings.py`).

## Terminal capture & indexing (optional)

Code lives in `app/terminal/` and `app/vector/`. Typical paths (respecting `XDG_DATA_HOME`, `MNEMOS_DB`, `CHROMA_DIR`):

- SQLite capture DB: `~/.local/share/mnemos/capture.db` (legacy fallback: `~/.local/share/chatAgent/capture.db`)
- Chroma directory: `~/.local/share/mnemos/chroma` (legacy fallback: `~/.local/share/chatAgent/chroma`)

Indexing example:

```bash
uv run python -m app.terminal.vector_index
```

## Debugging Redis

```bash
uv run python peek_redis.py
uv run python peek_redis.py <session_id>
```

## Frontend build

```bash
cd frontend
npm run build
```
