# MNEMOS

**Memory Network for Enrichment, Management, Orchestration and Synthesis**

*Building a connected, evolving memory system that captures, enriches, organizes and orchestrates knowledge into intelligence.*

MNEMOS is the system. RAG, web scraping, command tracking, PDF knowledge, agent workflows and synthesis are its subsystems.

## Identity

- **M — Memory**: Captures commands, scripts, documents, knowledge and context.
- **N — Network**: Connects information across sources, tools, workflows and knowledge domains.
- **E — Enrichment**: Augments stored knowledge with external information, web sources and contextual insights.
- **M — Management**: Organizes, indexes, tracks and maintains the knowledge and activity.
- **O — Orchestration**: Coordinates retrieval, tools, workflows and decision-making.
- **S — Synthesis**: Combines fragmented knowledge into actionable answers, summaries, insights and reasoning.

## Architecture direction

- **Memory** → SQLite (source of truth) + Chroma (rebuildable vector index), activity tracking, episodic memory
- **Network** → Relationships between commands, documents, projects, concepts and tools
- **Enrichment** → Web search, scraping, PDF ingestion, external knowledge
- **Management** → Memory lifecycle, indexing, deduplication, policies and permissions
- **Orchestration** → async turn pipeline, tool routing, workflows and execution control
- **Synthesis** → Retrieval, reasoning, summaries, recommendations and context assembly

## What’s in this repo

- **`app/`** — FastAPI backend: the plain async turn pipeline, Redis sessions/history, the Ollama-first LLM gateway, MCP servers/clients, the memory subsystem, and terminal/vector helpers.
- **`app/memory/`** — the memory layer (SQLite source of truth + Chroma index): store, hybrid retrieval, ingestion, links, lifecycle, synthesis, enrichment, redaction.
- **`app/mcp_servers/mnemos_mcp/`** — the outward-facing federating memory server (the contract with the master agent).
- **`frontend/`** — React UI (Vite). Dev server proxies `/api` to the backend.
- **`peek_redis.py`** — Debug helper to inspect encrypted session/history keys in Redis.
- **`Dockerfile`**, **`.github/workflows/ci.yml`** — container image and CI.

## Project layout

```
app/
  api/            FastAPI routes (SSE chat, history, sessions)
  pipeline.py     intent → MCP retrieval → generate (plain async)
  services/       chat, intent, history translation, sessions
  llm/            Ollama-first gateway (+ OpenAI REST), compat client
  memory/         SQLite+Chroma memory subsystem (P0–P5)
  mcp_servers/    terminal / filesystem / websearch / mnemos (stdio MCP)
  capabilities/   shared web search + filesystem logic
  vector/         embeddings + terminal-history index
  terminal/       shell capture + indexing
  config/         YAML + env settings
frontend/         React UI
```

## Requirements

- Python **3.12+**
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- Redis (sessions/message history)
- **Ollama** for the default LLM provider and embeddings (or set `LLM_PROVIDER=openai` + `OPENAI_API_KEY`)
- Optional: Node.js (for `frontend/`)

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

## Turn pipeline

Defined in `app/pipeline.py` as plain async functions (no graph engine):

1. **intent detect** — LLM-inferred intent (no fixed enum) via `app/services/intent_service.py`.
2. **mcp retrieval** — fetches intent-aware context via MCP (`app/mcp_client.py`).
3. **generate response** — streams or generates the final reply via the LLM gateway with history + retrieved context.

`stream_turn(...)` is used by the SSE `/chat` endpoint; `run_turn(...)` is the non-streaming variant.

## MCP servers (stdio)

Launched as subprocesses by `app/mcp_client.py`:

- **terminal-mcp** (`app/mcp_servers/terminal_mcp/server.py`) — searches terminal history (SQLite + Chroma).
- **filesystem-mcp** (`app/mcp_servers/filesystem_mcp/server.py`) — `read_file`, `list_dir` with allowed roots (default `/opt/chatbot`; override `FS_MCP_ROOTS`).
- **websearch-mcp** (`app/mcp_servers/websearch_mcp/server.py`) — web search via `ddgs`.

### mnemos-mcp (outward-facing memory server)

`app/mcp_servers/mnemos_mcp/server.py` is the **contract with the master agent**. It exposes a federating memory layer over MCP (stdio), so a master agent calls it as tools/nodes. It does **not** generate chat responses — that reasoning belongs to the master.

Run it with:

```bash
uv run python -m app.mcp_servers.mnemos_mcp.server
```

Every memory tool is scoped by `tenant` + `namespace` (defaults: `personal` / `default`).

| Group | Tools |
|-------|-------|
| Core | `remember`, `recall`, `forget`, `memories_list`, `update_memory` |
| Retrieval | `get_context`, `synthesize` |
| Ingestion | `ingest_document` (text/markdown/code, lazy PDF support) |
| Network | `link_memories`, `neighbors`, `traverse` |
| Enrichment | `enrich` (fetch + summarize URL), `search_web` |
| History | `search_terminal` |
| Ops | `reindex`, `health` |

## Memory subsystem (`app/memory/`)

SQLite is the **source of truth**; ChromaDB is a rebuildable vector index (`memories`
collection). Everything is scoped by tenant/namespace, secrets are redacted before
persistence, and writes are content-hash deduplicated.

| Module | Responsibility |
|--------|----------------|
| `store.py` | CRUD, dedup, soft-delete, importance/access stats, index sync |
| `retrieval.py` | Hybrid recall (vector + FTS5 keyword + recency + importance) and cited `build_context` |
| `ingest.py` | Document read → chunk → `remember` |
| `links.py` | Relationship graph over memories (`memory_links`) |
| `lifecycle.py` | Decay, TTL expiry, hard purge, near-duplicate consolidation |
| `synthesis.py` | Answer from memories with `[n]` citations (grounded, no invention) |
| `enrichment.py` | Fetch URL → extract/summarize → `remember` |
| `redact.py` | Secret redaction (tokens, keys, URL creds) |
| `worker.py` | Maintenance CLI |

Paths (env-overridable):

- SQLite: `MNEMOS_MEMORY_DB`, else `~/.local/share/mnemos/memory.db`
- Chroma: `CHROMA_DIR`, else `~/.local/share/mnemos/chroma`
- `OLLAMA_EMBED_MODEL` (default `nomic-embed-text`) — failed embeds leave `indexed=0` for `reindex` to fix.

Maintenance:

```bash
uv run python -m app.memory.worker stats
uv run python -m app.memory.worker reindex [--force] [--limit N]
uv run python -m app.memory.worker decay   [--half-life-days D] [--floor F]
uv run python -m app.memory.worker expire  [--ttl-days D]
uv run python -m app.memory.worker purge   [--older-than-days D]
uv run python -m app.memory.worker consolidate [--threshold T]
```

Self-contained checks (temp DB/Chroma + fake embeddings, no Ollama/network):

```bash
uv run python -m app.memory.test_memory
```

The shared capability logic lives in `app/capabilities/`, so the sub-servers and `mnemos-mcp` reuse it rather than duplicating it.

## LLM gateway

`app/llm/gateway.py` is **Ollama-first** (default provider) and provider-agnostic. It
uses plain `httpx` for both providers — no LangChain/LangGraph and no OpenAI SDK
dependency. OpenAI is supported over its REST API for when you need it.

Common env vars:

- `LLM_PROVIDER` (`ollama` | `openai`) or YAML `llm.provider` (default `ollama`)
- Ollama: `OLLAMA_BASE_URL` / `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`
- OpenAI: `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL` (optional; default `https://api.openai.com/v1`)

## Configuration

- YAML: `app/config/config.yaml` (+ env-specific files under `app/config/envs/` as used by `Settings.load_settings()`).
- Redis, session, and app settings are read from config plus environment/aliases (see `app/config/settings.py`).

Frequently used environment variables:

| Variable | Purpose | Default |
|----------|---------|---------|
| `LLM_PROVIDER` | `ollama` or `openai` | `ollama` |
| `OLLAMA_BASE_URL` / `OLLAMA_URL` | Ollama endpoint | `http://127.0.0.1:11434` |
| `OLLAMA_MODEL` | Chat model | YAML `llm.model` |
| `OLLAMA_EMBED_MODEL` | Embedding model | `nomic-embed-text` |
| `OPENAI_API_KEY` | OpenAI key (only if `LLM_PROVIDER=openai`) | — |
| `OPENAI_MODEL` / `OPENAI_BASE_URL` | OpenAI model / API base | YAML `llm.model` / `https://api.openai.com/v1` |
| `MNEMOS_MEMORY_DB` | Memory SQLite path | `~/.local/share/mnemos/memory.db` |
| `CHROMA_DIR` | Chroma directory | `~/.local/share/mnemos/chroma` |
| `MNEMOS_DB` | Terminal capture DB | `~/.local/share/mnemos/capture.db` |
| `FS_MCP_ROOTS` | Allowed filesystem roots | `/opt/chatbot` |

## Testing & CI

Tests are self-contained runnable scripts (no pytest, no network/Ollama needed):

```bash
uv run python -m app.memory.test_memory      # memory subsystem (P0–P5)
uv run python -m app.terminal.test_capture   # terminal capture policy
```

`.github/workflows/ci.yml` runs byte-compile, an import smoke test, and both scripts.

## Docker

```bash
docker build -t mnemos .
docker run --rm -p 8006:8006 \
  -e LLM_PROVIDER=ollama -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
  -v mnemos-data:/root/.local/share/mnemos mnemos
```

Redis connection (`redis.host`/`port`) comes from `app/config/config.yaml`; mount or bake a
config with your Redis host when running in a container.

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
