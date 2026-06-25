# API & Data Contracts

Shapes that flow between the services in [`architecture.mermaid`](architecture.mermaid). Per-service design context is in [`services.md`](services.md); tech decisions that affect the wire format are in [`tech-choices.md`](tech-choices.md).

## Conventions

- All payloads are JSON.
- All payloads have a `schema_version` integer so we can evolve without breaking older callers.
- IDs are UUIDv4 strings unless noted.
- Timestamps are ISO-8601 UTC.
- "Optional" means the field may be absent; absent is distinct from `null` for non-optional fields.

`> OPEN:` Decide on a schema validation library (pydantic is the obvious choice for Python; dataclasses + manual validation is the alternative).

---

## 1. UI → API Gateway

`POST /sessions/{session_id}/messages`

```json
{
  "schema_version": 1,
  "message_id": "uuid",
  "content": "string — raw user text",
  "client_metadata": {
    "client": "string",
    "requested_response_mode": "answer | sources | clarify"
  }
}
```

Response (synchronous, see `tech-choices.md` for streaming):

```json
{
  "schema_version": 1,
  "message_id": "uuid",
  "answer": "string — synthesized response",
  "sources": [
    {
      "url": "string",
      "title": "string",
      "snippet": "string",
      "provider": "string"
    }
  ],
  "response_mode": "answer | sources | clarify",
  "conversation_state_id": "uuid"
}
```

---

## 2. API Gateway → Orchestration

The gateway forwards the user message as-is plus an authenticated identity. Orchestration owns classification and synthesis; intent is derived from the LLM call, not from a separate NLP step.

```json
{
  "schema_version": 1,
  "session_id": "uuid",
  "message_id": "uuid",
  "content": "string",
  "client_metadata": {
    "client": "string",
    "requested_response_mode": "answer | sources | clarify"
  }
}
```

Response:

```json
{
  "schema_version": 1,
  "message_id": "uuid",
  "answer": "string — synthesized response",
  "sources": [
    {
      "url": "string",
      "title": "string",
      "snippet": "string",
      "provider": "string"
    }
  ],
  "response_mode": "answer | sources | clarify"
}
```

---

## 3. Dialogue Mgmt → Orchestration

Before calling Orchestration, Dialogue Mgmt loads the session and resolves references. The resolved payload is what Orchestration actually reasons over.

```json
{
  "schema_version": 1,
  "session_id": "uuid",
  "message_id": "uuid",
  "resolved_question": "string — fully resolved, no pronouns",
  "context_turns": [
    {
      "role": "user | assistant",
      "content": "string",
      "timestamp": "ISO-8601"
    }
  ],
  "response_mode": "answer | sources | clarify"
}
```

---

## 4. Orchestration → Web Search

```json
{
  "schema_version": 1,
  "query": "string",
  "options": {
    "max_results": 10,
    "freshness": "any | day | week | month | year",
    "domain_filter": ["string — optional allow-list"],
    "language": "en"
  }
}
```

Response:

```json
{
  "schema_version": 1,
  "query": "string",
  "results": [
    {
      "url": "string",
      "title": "string",
      "snippet": "string",
      "published_at": "ISO-8601 or null",
      "provider": "string",
      "raw_score": 0.0
    }
  ],
  "provider_meta": {
    "provider": "string",
    "total_results": 0,
    "cached": false
  }
}
```

---

## 5. Dialogue Mgmt → Conversation Store

Operations: `put_conversation_state`, `get_conversation_state`.

**Conversation state:**

```json
{
  "schema_version": 1,
  "session_id": "uuid",
  "created_at": "ISO-8601",
  "updated_at": "ISO-8601",
  "turns": [
    {
      "role": "user | assistant",
      "content": "string",
      "message_id": "uuid",
      "timestamp": "ISO-8601",
      "sources": ["url — only on assistant turns"]
    }
  ]
}
```

---

## 6. Web Search Service ↔ Cache

Operations: `lookup_cached_search(query_hash)`, `cache_search(entry)`.

**Search cache entry:**

```json
{
  "schema_version": 1,
  "query_hash": "string — sha256 of normalized query",
  "query": "string",
  "results": "[SearchResult array — see section 4]",
  "cached_at": "ISO-8601",
  "ttl_seconds": 86400
}
```

The Cache is also the future home for an optional `answer_cache` entry if we decide to add it (see `services.md` → Cache → `> OPEN:`).

---

## 7. Orchestration → Dialogue Mgmt (response)

Same shape as the API Gateway response in section 2, plus an optional `intent` field for downstream visibility (informational; not authoritative for routing):

```json
{
  "schema_version": 1,
  "message_id": "uuid",
  "answer": "string",
  "sources": ["..."],
  "response_mode": "answer | sources | clarify",
  "intent": "new_question | follow_up | clarify | sources_request"
}
```

---

## Internal vs external boundaries

- External: only the API Gateway ↔ UI boundary. That's the one a future mobile client or webhook would hit.
- Everything else is internal. If we ever split services into separate processes, all of 2–7 become HTTP/gRPC calls; if we keep them as modules in one process, they're just function calls with these shapes.

`> OPEN:` Single-process for R&D speed, multi-process only when we actually need it. See `tech-choices.md`.

---

## Evolution

When `schema_version` increments:
- Old fields stay (never remove in v+1).
- New fields are optional.
- A version compatibility matrix lives at the bottom of this doc — to be filled in once we have a v2.