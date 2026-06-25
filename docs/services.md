# Services

Per-service design notes for the components in [`architecture.mermaid`](architecture.mermaid). Each section covers responsibility, key operations, dependencies, and open questions. Data shapes mentioned here live in [`contracts.md`](contracts.md); external dependencies are surveyed in [`external-deps.md`](external-deps.md); tech decisions still pending are tracked in [`tech-choices.md`](tech-choices.md).

Acceptance criteria traceability: every requirement in [`user_story.md`](user_story.md) maps to one or more services below.

---

## API Gateway

**Responsibility:** Single entry point for the UI. Terminates TLS, authenticates the request, applies rate limiting, routes to Orchestration, and streams (or buffers) the synthesized answer back to the UI.

**Key operations:**
- TLS termination, auth check, per-IP/per-token rate limiting
- Forward to Orchestration
- Stream the synthesized answer back to the UI (SSE / WebSocket)
- Light request logging (latency, status, request id)

**Dependencies:** Orchestration.

**Notes:**
- Currently no real auth — local single-user app, but the gateway is the right place to add it if we ever expose this beyond localhost.
- Streaming vs full response is a UX decision tied to the frontend; see `tech-choices.md` §4.
- WebSocket vs HTTP/SSE depends on whether we want server-push for long-running synthesis; see `tech-choices.md` §3.
- HTTP framework candidate is FastAPI; see `tech-choices.md` §9.

`> OPEN:` Auth model — even for a personal agent, do we want an API key in the frontend `.env` to keep casual LAN access out?

---

## Orchestration Service

**Responsibility:** The brain. Receives a user turn (with conversation context already resolved by Dialogue Mgmt), reasons over it, decides whether/how to search, calls the Web Search Service, calls the LLM to synthesize the answer + citations, and returns the result. Internally handles intent/entity classification inline via LLM prompting — no separate NLP service.

**Key operations:**
- Receive resolved question + context turns from Dialogue Mgmt
- Classify intent inline (new question vs follow-up vs clarify vs sources request) via LLM
- Decompose question into 1..N search queries (LLM-driven)
- Dispatch searches (parallel where independent)
- Fetch and rank results
- Optionally fetch full page content for top results (delegates to Web Search Service)
- Call LLM to synthesize answer + citations from gathered evidence
- Return synthesized answer + sources + turn metadata to Dialogue Mgmt
- Read/write to the answer cache (idempotent re-renders of the same question)

**Dependencies:** LLM, Web Search Service, Cache. Indirectly: Dialogue Mgmt for context. See `tech-choices.md` §1 (LLM), §2 (search), §14 (prompts).

**Notes:**
- This is where most of the interesting logic lives. Start with a single round (one search round → one synthesis) and add multi-round retrieval only if quality needs it.
- The "synthesize and cite" step is the hard one — the LLM must actually use the retrieved content, not hallucinate. Prompt design matters more than model choice here.
- Intent classification is a single prompt call inside this service, not a separate component. If profiling later shows the extra LLM call is too costly, the cheaper move is a smaller/cheaper model on the same call site — not a new service.

`> OPEN:` Do we want a search-result cache (Cache) to avoid re-searching identical queries? Cheap win for personal use.

---

## Dialogue Management Service

**Responsibility:** Owns conversation state. Given a new turn + session id, resolves references against prior turns ("it"/"that" → specific prior topic), constructs the context window the LLM will see, and decides response shape (concise answer vs "show sources" vs follow-up prompt). Persists every turn to the Conversation Store.

**Key operations:**
- Load conversation state by session id
- Resolve pronouns and references to prior topics
- Decide response mode (answer, sources, clarify)
- Assemble context-turns payload for Orchestration
- Append turn to conversation state after Orchestration responds

**Dependencies:** Conversation Store.

**Notes:**
- State is per-session, scoped to one user. No cross-user concerns in v1.
- This is the service that makes the "handle follow-up questions" acceptance criterion work.
- Context window budgeting lives here — not in Orchestration. As conversations grow, this service decides what to truncate or summarize before passing to the LLM.

`> OPEN:` Where does session id come from — gateway-issued, or client-issued? For local single-user, either works.

---

## Web Search Service

**Responsibility:** The only thing in the system that talks to external search APIs. Wraps one or more providers behind a single internal interface so Orchestration doesn't care which provider is in use. Also owns the search-result cache so identical queries don't burn provider quota.

**Key operations:**
- Accept search query + options (count, freshness, domain filter)
- Check Cache for a recent result set; return on hit
- On miss: call provider, normalize response to internal `SearchResult` shape, write to Cache with TTL
- Return list of `SearchResult`s to Orchestration

**Dependencies:** External web search provider(s), Cache. Survey in [`external-deps.md`](external-deps.md).

**Notes:**
- Abstraction boundary matters: if we change provider, only this service changes. Keep the internal contract stable.
- For v1, one provider is fine. Add a second only if we want to fuse results or use one for breadth and one for freshness.
- Caching here (not in Orchestration) means we share hits across sessions and across different questions that reduce to the same query — a meaningful win on personal-scale traffic.

`> OPEN:` Should this service also do page-fetching (HTML → text extraction)? Many providers return snippets only; full content often needs a separate fetch. See `external-deps.md` for which providers do this for us.

---

## Conversation Store

**Responsibility:** Persist conversation history per session. Nothing else lives here — search-result caching is a separate concern (see Cache).

**Key operations:**
- Conversation CRUD by session id
- List sessions / list turns within a session

**Dependencies:** None internal.

**Notes:**
- For R&D, SQLite is the obvious starting point — single file, no server, easy to inspect.
- Schema is small (sessions + turns). Indexes on `(session_id, timestamp)` are sufficient.
- We do not need vector search over conversation history for v1 — see `tech-choices.md` §8.

`> OPEN:` SQLite vs something else (DuckDB? JSON files for now?). See `tech-choices.md`.

---

## Cache

**Responsibility:** Hold short-TTL results that would otherwise re-cost the same money: search result sets keyed by query hash, and optionally synthesized answers keyed by resolved question. Pure key-value; not a system of record.

**Key operations:**
- `get(key)` / `set(key, value, ttl)`
- `invalidate(key)` (manual; TTL is the usual expiry path)

**Dependencies:** None internal.

**Notes:**
- For R&D, the same SQLite file as Conversation Store is fine — different tables, same process. If cache traffic grows, this is the easiest thing to split out (Redis, in-memory LRU, etc.).
- Search-result caching lives in the Web Search Service; answer caching (if we add it) lives in Orchestration. Both write to the same Cache backend.
- TTLs are policy, not architecture. Start generous (24h for search, 1h for answers) and tighten as we observe usage.

`> OPEN:` Do we want an answer cache at all? Useful for repeated questions, risky if answers need to be fresh.

---

## LLM Provider

**Responsibility:** External. Provides the reasoning + generation capability that Orchestration calls into. Treated as an opaque dependency — only Orchestration talks to it.

**Notes:**
- See `tech-choices.md` §1 for the model-selection question. Both intent classification and answer synthesis are calls into the same provider; splitting models is an optimization, not an architectural choice.
- Treated as a synchronous, latency-bounded dependency for v1. Multi-minute async orchestration would change this — see `tech-choices.md` §3.

---

## Acceptance criteria → services

| Criterion (`user_story.md`)                     | Service(s)                                          |
|--------------------------------------------------|-----------------------------------------------------|
| Perform web search from multiple sources         | Web Search Service                                  |
| Analyze and synthesize information              | Orchestration Service (LLM-driven)                  |
| Present concise conversational summary           | Orchestration → Dialogue Mgmt → API Gateway         |
| Provide sources on request                      | Orchestration (always returns sources) → Dialogue Mgmt (decides when to surface) |
| Handle follow-up questions                      | Dialogue Mgmt (context resolution) + Orchestration  |

---

## Cross-cutting concerns

These don't belong to a single service but affect all of them:

- **Frontend** — drives the streaming-vs-buffered decision and the API Gateway's contract shape. See `tech-choices.md` §4, §6.
- **Deployment** — currently local-only; see `tech-choices.md` §11. Single-process vs multi-process (`tech-choices.md` §5) decides how many of the services above become real processes vs in-process modules.