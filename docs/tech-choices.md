# Tech Choices & Open Questions

Decisions we still need to make, and what we're currently leaning toward. Every `OPEN:` here has a corresponding flag in [`services.md`](services.md) and/or [`contracts.md`](contracts.md) so we know what gets affected when we resolve it.

When a question is resolved, replace the `OPEN:` block with a `DECIDED:` block recording the choice and one-line rationale.

---

## 1. LLM provider

`> OPEN:` Which model family do we use for (a) inline intent classification, (b) query decomposition + answer synthesis — both as calls from Orchestration?

**Current thinking:**
- Both calls go through the same provider. Classification is structured output, not creative work — a small/cheap model handles it fine. Synthesis wants quality.
- Using the same model for both is fine for v1; splitting is an optimization.
- Anthropic Claude is the default-leaning choice for synthesis (per `CLAUDE.md` tooling notes), with a smaller/cheaper tier reserved for the classification step.

**Affects:** Orchestration Service, `pyproject.toml` deps, `.env` keys.

---

## 2. Search provider

`> OPEN:` Which external search API?

**Current thinking:** Tavily, based on [`external-deps.md`](external-deps.md). Built for AI agents, lowest post-processing burden, free tier is enough for dev.

**Affects:** Web Search Service, `backend/.env` (key), `pyproject.toml` deps.

---

## 3. Sync vs async orchestration

`> OPEN:` Is the request/response cycle sync (HTTP request → wait → response) or async (return a job id, poll/WebSocket for completion)?

**Current thinking:** Sync for v1. A personal agent's typical synthesis round takes 5–30 seconds; that's tolerable as a single blocking HTTP call with a reasonable timeout. Async is the right answer only when we expect multi-minute synthesis or fan-out to many parallel sub-tasks.

**Affects:** API Gateway contract, `contracts.md` §1, `tech-choices.md` §4 (frontend streaming).

---

## 4. Streaming vs buffered response

`> OPEN:` Does the API Gateway stream the answer token-by-token (SSE / WebSocket) or buffer and return the full synthesized text?

**Current thinking:** Buffered for v1. Streaming is nicer UX but adds frontend complexity (token rendering, abort handling). Worth it once the basic flow works.

**Affects:** API Gateway contract, frontend stack.

---

## 5. Single-process vs multi-process

`> OPEN:` Are the services in [`architecture.mermaid`](architecture.mermaid) separate processes, or modules in one backend process?

**Current thinking:** Single Python process with module boundaries for v1. Each "service" is a directory under `backend/` with a clean interface; no HTTP between them. Promote to separate processes only when we need independent scaling or fault isolation.

**Affects:** All of `contracts.md` (internal vs external boundaries), deployment, dev loop.

---

## 6. Frontend stack

`> OPEN:` What is the client?

**Current thinking:** Web app first. Either:
- Plain HTML + a small JS bundle (no framework) — minimal deps, fastest R&D loop
- A simple SPA (React/Svelte/Vue) — easier state management once conversation UI grows

Defer until the backend has something to render. Don't pick before we know what the chat UX actually needs.

**Affects:** `frontend/` layout, `frontend/.env`, build tooling.

---

## 7. Conversation Store backend

`> OPEN:` SQLite, DuckDB, or JSON files for v1?

**Current thinking:** SQLite. Single file, zero server, easy to inspect, plenty fast for personal use. JSON files would work for conversation state but searching/filtering becomes painful. Same SQLite file also backs the Cache (different tables).

**Affects:** Conversation Store, Cache, `pyproject.toml` (sqlite3 is in stdlib, so probably no new dep), schema migrations.

---

## 8. Vector store / semantic memory

`> OPEN:` Do we want a vector index for cross-session semantic retrieval?

**Current thinking:** No, not for v1. The acceptance criteria don't require it — they're about a single conversation's ability to search the live web. Vector memory is a "save what I've learned so I can recall it later" feature, which is a different product.

**Affects:** Conversation Store + Cache (would add a vector backend like `sqlite-vss` or a separate `chromadb` dep), possibly Orchestration (would add a retrieval step).

---

## 9. HTTP framework

`> OPEN:` FastAPI vs Flask vs something else for the API Gateway?

**Current thinking:** FastAPI. Async-friendly, built-in pydantic integration (matches [`contracts.md`](contracts.md) validation strategy), auto OpenAPI docs for free.

**Affects:** `pyproject.toml`, API Gateway code, `contracts.md` validation.

---

## 10. Python web framework for non-Gateway services

`> OPEN:` If/when services become separate processes, what do they speak?

**Current thinking:** HTTP + JSON for now. gRPC is overkill for personal-scale. Message queue (Redis/NATS) is overkill until we have actual async workflows.

**Affects:** [`contracts.md`](contracts.md) wire format, deployment.

---

## 11. Deployment / runtime

`> OPEN:` Where does this run?

**Current thinking:** Local laptop. `python -m mrchatagent` (or similar) starts the backend; frontend served by the same process or a tiny static server. No Docker, no cloud, no CI until we need to share it.

**Affects:** `pyproject.toml` scripts, `README.md`, dev workflow.

---

## 12. Test strategy

`> OPEN:` How do we test, especially the synthesis step?

**Current thinking:**
- Unit tests for pure logic (query parsing, result normalization).
- Contract tests that verify each service's input/output matches [`contracts.md`](contracts.md).
- The synthesis prompt itself gets a small eval set — hand-written Q&A pairs we run the prompt against and eyeball.
- No external-API-in-CI for v1 — those calls cost money and are flaky. Mock the Web Search Service and LLM in tests.

**Affects:** `pyproject.toml` (pytest + a mock HTTP library), `backend/` test layout.

---

## 13. Schema validation

`> OPEN:` pydantic vs dataclasses for [`contracts.md`](contracts.md) shapes?

**Current thinking:** pydantic v2. Type-checked at runtime, plays well with FastAPI if we pick it, and the `schema_version` migration story is cleaner.

**Affects:** Every service that takes or returns a contract payload.

---

## 14. Prompt management

`> OPEN:` Where do LLM prompts live?

**Current thinking:** A `prompts/` directory under `backend/`, one file per prompt, versioned in git. No prompt registry / no LangSmith for v1. If a prompt becomes a thing we tune often, promote it.

**Affects:** Orchestration Service (intent classification + query decomposition + synthesis prompts all live here), dev workflow.

---

## 15. Answer cache (now that Cache exists)

`> OPEN:` Now that the Cache is split out, do we add an answer-cache entry in addition to the search-result cache?

**Current thinking:** No for v1. Search-result cache is a clear win (avoids re-spending provider credits on identical queries). Answer cache is murkier — saves LLM cost on repeated questions, but risks serving stale answers and adds invalidation complexity. Defer until we see real repeat-question traffic.

**Affects:** Cache, Orchestration (would add a `lookup_answer_cache` step before LLM call).