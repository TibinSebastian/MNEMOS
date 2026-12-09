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

- **`src/app/`** — FastAPI backend: the plain async turn pipeline, Redis sessions/history, the Ollama-first LLM gateway, MCP servers/clients, the memory subsystem, and terminal/vector helpers.
- **`src/app/memory/`** — the memory layer (SQLite source of truth + Chroma index): store, hybrid retrieval, ingestion, links, lifecycle, synthesis, enrichment, redaction.
- **`src/app/mcp_servers/mnemos_mcp/`** — the outward-facing federating memory server (the contract with the master agent).
- **`frontend/`** — React UI (Vite). Dev server proxies `/api` to the backend.
- **`peek_redis.py`** — Debug helper to inspect encrypted session/history keys in Redis.
- **`Dockerfile`**, **`.github/workflows/ci.yml`** — container image and CI.

## Project layout

```
src/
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
frontend/           React UI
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
| `GET` | `/api/v1/chatbot/?mode=readiness|liveness` | Health report. Preserves `status/timestamp/services`; adds `mode` and per-check `checks` (ok/status/critical/latency_ms/error). No secrets exposed. |
| `POST` | `/api/v1/chatbot/chat` | **SSE** stream (`text/event-stream`). Body: `{ "message": "...", "session_id"?: "...", "turn_id"?: "..." }`. Headers: `X-Tenant`, `X-Namespace` (defaults from config). Events: `session` (session_id, turn_id), `content`, `done`, `error`. |
| `GET` | `/api/v1/chatbot/history/{session_id}` | Message history (tenant/namespace scoped) |
| `GET` | `/api/v1/chatbot/session/{session_id}` | Session info (scoped) |
| `GET` | `/api/v1/chatbot/sessions` | List sessions (scoped) |
| `DELETE` | `/api/v1/chatbot/session/{session_id}` | Delete session (scoped) |

Health states: `healthy` (critical+optional ok), `degraded` (critical ok, optional unavailable), `unhealthy` (critical storage unavailable).

## Turn pipeline

Defined in `src/app/pipeline.py` as plain async functions (no graph engine):

1. **intent detect** — LLM-inferred intent (no fixed enum) via `src/app/services/intent_service.py`.
2. **memory recall (in-process)** — hybrid local retrieval from SQLite+Chroma (`src/app/memory/retrieval.py`) scoped by tenant/namespace/session; never routed through stdio MCP.
3. **MCP retrieval** — fetches intent-aware external context via MCP (`src/app/mcp_client.py`) with timeout + `sys.executable`.
4. **generate response** — streams/generates reply via LLM gateway with history + merged memory/MCP context.
5. **episodic commit** — on successful completion only, redacted user/assistant turns are committed transactionally (`turn_id` idempotency); cancelled/failed turns are not committed.

`stream_turn(...)` is used by the SSE `/chat` endpoint; `run_turn(...)` is the non-streaming variant. Retrieval and synthesis remain separate modules.

## MCP servers (stdio)

Launched as subprocesses by `src/app/mcp_client.py`:

- **terminal-mcp** (`src/app/mcp_servers/terminal_mcp/server.py`) — searches terminal history (SQLite + Chroma).
- **filesystem-mcp** (`src/app/mcp_servers/filesystem_mcp/server.py`) — `read_file`, `list_dir` with allowed roots (default `/opt/chatbot`; override `FS_MCP_ROOTS`).
- **websearch-mcp** (`src/app/mcp_servers/websearch_mcp/server.py`) — web search via `ddgs`.

### mnemos-mcp (outward-facing memory server)

`src/app/mcp_servers/mnemos_mcp/server.py` is the **contract with the master agent**. It exposes a federating memory layer over MCP (stdio), so a master agent calls it as tools/nodes. It does **not** generate chat responses — that reasoning belongs to the master.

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

## Memory subsystem (`src/app/memory/`)

SQLite is the **source of truth**; ChromaDB is a rebuildable vector index (`memories`
collection). Writes persist to SQLite first (`indexed=0` on embed failure) and can be
reindexed/rebuilt from SQLite. Everything is scoped by tenant/namespace, secrets are
redacted before persistence, and writes are content-hash deduplicated.

Memory types (stored in `kind`): `episodic` (chat turns), `semantic` (facts/docs), `procedural` (runbooks/steps).

| Module | Responsibility |
|--------|----------------|
| `db.py`/`migrations.py` | SQLite schema, explicit migrations (`user_version`), scope validation |
| `store.py` | CRUD, dedup, soft-delete, importance/access stats, index sync, scoped rebuild |
| `retrieval.py` | Hybrid recall (vector + FTS5/LIKE keyword + recency + importance), kind filtering, cited `build_context` |
| `ingest.py` | Unified connector ingestion (text/markdown/code/PDF/web URL): normalize→redact→chunk→persist→index |
| `episodic.py` | Episode/turn commit (transactional, idempotent turn_id+role), summarization, close/delete, retention |
| `links.py` | Relationship graph over memories (`memory_links`) |
| `lifecycle.py` | Decay, TTL expiry, hard purge, near-duplicate consolidation |
| `synthesis.py` | Grounded synthesis from provided evidence (no retrieval inside pure function), citation/insufficiency handling |
| `enrichment.py` | Fetch URL → summarize → unified ingestion |
| `redact.py` | Secret redaction (tokens, keys, URL creds) |
| `worker.py` | Maintenance CLI |

Supported ingestion sources: plain text, Markdown, code/text files, PDF (`pypdf`, text extraction; page provenance preserved; scanned/empty PDFs rejected), web URLs (fetched/extracted then ingested). Ingestion tracks source checksums in `ingestion_sources`; unchanged re-ingest is deduped, changed source replaces active source memories predictably.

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

The shared capability logic lives in `src/app/capabilities/`, so the sub-servers and `mnemos-mcp` reuse it rather than duplicating it.

## LLM gateway

`src/app/llm/gateway.py` is **Ollama-first** (default provider) and provider-agnostic. It
uses plain `httpx` for both providers — no LangChain/LangGraph and no OpenAI SDK
dependency. OpenAI is supported over its REST API for when you need it.

Common env vars:

- `LLM_PROVIDER` (`ollama` | `openai`) or YAML `llm.provider` (default `ollama`)
- Ollama: `OLLAMA_BASE_URL` / `OLLAMA_URL`, `OLLAMA_MODEL`, `OLLAMA_EMBED_MODEL`
- OpenAI: `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_BASE_URL` (optional; default `https://api.openai.com/v1`)

## Configuration

- YAML: `src/app/config/config.yaml` (+ env-specific files under `src/app/config/envs/` as used by `Settings.load_settings()`).
- Redis, session, app, and memory settings are read from config plus environment/aliases (see `src/app/config/settings.py`).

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

Memory config (`src/app/config/config.yaml` `memory:`): `enabled`, `namespace_default`, `episodic_retention_days` (180), `episode_summary_every` (20), `recall_k`, `context_max_chars`.

## Security / scope assumptions

- Single-user default: `X-Tenant`/`X-Namespace` headers and configured defaults are used for scope. **Multi-user deployments must derive tenant from authenticated identity and authorize namespace access** (do not trust client-supplied tenant headers).
- Missing tenant/namespace is rejected by internal memory/session operations.
- Redis history/conversation keys are tenant+namespace scoped (`history:{tenant}:{namespace}:{session_id}`, `session:{tenant}:{namespace}:{session_id}`).
- Secrets are redacted before memory persistence; health responses do not expose credentials.

## Known limitations (Phase 1)

- No autonomous agent runtime/graph DB/entity extraction/advanced consolidation.
- PDF ingestion is text-extraction only (no OCR); scanned/empty PDFs are rejected.
- OpenAI health is config-validated (no remote probe). Ollama/Redis health use short timeouts.
- Chat streaming uses normal context injection (not automatic grounded-synthesis rewrite); `synthesize` tool/wrapper is available for grounded answers.
- Redis is still used for session/message history; durable memory is SQLite/Chroma.

## Local runtime data

Runtime DB/log files (`*.db`, `*.sqlite*`, `*.log`) are gitignored. Memory defaults to `~/.local/share/mnemos/` (`MNEMOS_MEMORY_DB`, `CHROMA_DIR`, `MNEMOS_DB`); do not commit local capture/memory DBs.

## Testing & CI

Tests are self-contained runnable scripts (no pytest, no external API/Ollama/Redis required; fake embedders/stubs used):

```bash
uv run python -m app.memory.test_migrations
uv run python -m app.memory.test_memory
uv run python -m app.memory.test_scope
uv run python -m app.memory.test_scope_step2
uv run python -m app.memory.test_episodic
uv run python -m app.memory.test_recall_pipeline
uv run python -m app.memory.test_ingest_step5
uv run python -m app.memory.test_synthesis_step6
uv run python -m app.infra.test_health_step7
uv run python -m app.tests.test_phase1_integration
uv run python -m app.terminal.test_capture
```

`.github/workflows/ci.yml` runs byte-compile, import smoke (`app.main`), and the full Phase 1 regression suite above.

## Docker

```bash
docker build -t mnemos .
docker run --rm -p 8006:8006 \
  -e LLM_PROVIDER=ollama -e OLLAMA_BASE_URL=http://host.docker.internal:11434 \
  -v mnemos-data:/root/.local/share/mnemos mnemos
```

Redis connection (`redis.host`/`port`) comes from `src/app/config/config.yaml`; mount or bake a
config with your Redis host when running in a container.

## Terminal capture & indexing (optional)

Code lives in `src/app/terminal/` and `src/app/vector/`. Typical paths (respecting `XDG_DATA_HOME`, `MNEMOS_DB`, `CHROMA_DIR`):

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
