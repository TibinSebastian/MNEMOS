#!/usr/bin/env python3
"""MCP server: MNEMOS federating memory layer.

Contract with the master agent (which owns reasoning/orchestration). Over MCP
(stdio) it exposes memory capabilities:

  Memory core   remember / recall / forget / memories_list / update_memory
  Retrieval     get_context / synthesize
  Ingestion     ingest_document
  Network       link_memories / neighbors / traverse
  Enrichment    enrich / search_web
  History       search_terminal
  Ops           reindex / health

Every memory operation is scoped by `tenant` + `namespace`.
"""
from __future__ import annotations

import json
import os

from mcp.server.fastmcp import FastMCP

from app.capabilities.websearch import web_search as _web_search
from app.memory import enrichment as _enrichment
from app.memory import ingest as _ingest
from app.memory import links as _links
from app.memory import retrieval as _retrieval
from app.memory import store as _store
from app.memory import synthesis as _synthesis
from app.memory.db import memory_db_path
from app.vector.terminal_store import search_terminal_commands as _search_terminal
from app.config.settings import settings

mcp = FastMCP("mnemos-mcp")


def _scope(tenant: str | None, namespace: str | None) -> tuple[str, str]:
    return (
        (tenant or settings.app.default_tenant).strip(),
        (namespace or settings.app.default_namespace).strip(),
    )


# --------------------------------------------------------------------------- #
# Memory core
# --------------------------------------------------------------------------- #
@mcp.tool()
def remember(
    text: str,
    tags: list[str] | None = None,
    source: str | None = None,
    metadata: dict | None = None,
    importance: float = 0.5,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Store a memory (redacted, deduped by content hash, embedded via Ollama)."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _store.remember(
            text, tenant=tenant, namespace=namespace, tags=tags or [], source=source or "",
            metadata=metadata or {}, importance=importance,
        )
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def recall(
    query: str,
    k: int = 8,
    tags: list[str] | None = None,
    tenant: str | None = None,
    namespace: str | None = None,
) -> list[dict]:
    """Hybrid recall (vector + keyword + recency + importance) with provenance."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _retrieval.recall(
            query, tenant=tenant, namespace=namespace, k=min(max(int(k), 1), 50), tags=tags or []
        )
    except Exception as e:
        return [{"error": str(e)}]


@mcp.tool()
def forget(
    memory_id: str,
    hard: bool = False,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Delete a memory (soft by default; hard removes the row and index entry)."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _store.forget(memory_id, tenant=tenant, namespace=namespace, hard=hard)
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def memories_list(
    limit: int = 20,
    offset: int = 0,
    tenant: str | None = None,
    namespace: str | None = None,
) -> list[dict]:
    """List stored memories (newest first), paginated."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _store.memories_list(
            tenant=tenant, namespace=namespace,
            limit=min(max(int(limit), 1), 500), offset=max(0, int(offset)),
        )
    except Exception as e:
        return [{"error": str(e)}]


@mcp.tool()
def update_memory(
    memory_id: str,
    text: str | None = None,
    tags: list[str] | None = None,
    importance: float | None = None,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Update a memory's text/tags/importance (re-embeds and re-indexes)."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        out = _store.update(
            memory_id, tenant=tenant, namespace=namespace, text=text, tags=tags, importance=importance
        )
        return out or {"error": "memory not found"}
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
# Retrieval / synthesis
# --------------------------------------------------------------------------- #
@mcp.tool()
def get_context(
    query: str,
    k: int = 8,
    max_chars: int = 4000,
    include_terminal: bool = True,
    include_web: bool = False,
    tenant: str | None = None,
    namespace: str | None = None,
) -> str:
    """Federate memories + terminal history (+ optional web) into one context block."""
    tenant, namespace = _scope(tenant, namespace)
    k = min(max(int(k), 1), 50)
    parts: list[str] = []

    try:
        ctx = _retrieval.build_context(
            query, tenant=tenant, namespace=namespace, k=k, max_chars=max_chars
        )
        parts.append("### Memories\n" + (ctx["context"] or "(no matching memories)"))
    except Exception as e:
        parts.append(f"### Memories\n(unavailable: {e})")

    if include_terminal:
        try:
            term = _search_terminal(query, n=min(k, 20))
            if isinstance(term, list) and term and not (isinstance(term[0], dict) and "error" in term[0]):
                parts.append("### Terminal history\n" + json.dumps(term, indent=2, ensure_ascii=False))
        except Exception as e:
            parts.append(f"### Terminal history\n(unavailable: {e})")

    if include_web:
        web = _web_search(query, 5)
        if isinstance(web, list) and web and not (isinstance(web[0], dict) and "error" in web[0]):
            parts.append("### Web search\n" + json.dumps(web, indent=2, ensure_ascii=False))

    return "\n\n".join(parts).strip()


@mcp.tool()
def synthesize(
    query: str,
    k: int = 8,
    max_chars: int = 4000,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Answer the query from stored memories, with grounded citations."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _synthesis.synthesize_for_query(
            query, tenant=tenant, namespace=namespace, k=min(max(int(k), 1), 50), max_chars=max_chars
        )
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
# Ingestion
# --------------------------------------------------------------------------- #
@mcp.tool()
def ingest_document(
    path: str | None = None,
    text: str | None = None,
    url: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    chunk_size: int = 1000,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Ingest a document (file/text/url): normalize, redact, chunk, persist, index."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _ingest.ingest_document(
            path=path, text=text, url=url, tenant=tenant, namespace=namespace,
            source=source, tags=tags or [], chunk_size=chunk_size,
        )
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
# Network (relationships)
# --------------------------------------------------------------------------- #
@mcp.tool()
def link_memories(
    src_id: str,
    dst_id: str,
    relation: str = "related",
    weight: float = 1.0,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Create/update a directed link between two memories."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _links.add_link(
            src_id, dst_id, tenant=tenant, namespace=namespace, relation=relation, weight=weight
        )
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def neighbors(
    memory_id: str,
    direction: str = "both",
    relation: str | None = None,
    tenant: str | None = None,
    namespace: str | None = None,
) -> list[dict]:
    """List memories linked to `memory_id` (direction: in|out|both)."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _links.neighbors(
            memory_id, tenant=tenant, namespace=namespace, direction=direction, relation=relation
        )
    except Exception as e:
        return [{"error": str(e)}]


@mcp.tool()
def traverse(
    memory_id: str,
    depth: int = 2,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Traverse the relationship graph up to `depth` hops."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _links.traverse(memory_id, tenant=tenant, namespace=namespace, depth=depth)
    except Exception as e:
        return {"error": str(e)}


# --------------------------------------------------------------------------- #
# Enrichment / history
# --------------------------------------------------------------------------- #
@mcp.tool()
def enrich(
    url: str,
    tags: list[str] | None = None,
    summarize: bool = True,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Fetch a URL, extract (and optionally summarize) text, and store as memory."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _enrichment.enrich_url(
            url, tenant=tenant, namespace=namespace, tags=tags or [], summarize_text=summarize
        )
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def search_web(query: str, max_results: int = 5) -> list[dict]:
    """Search the web via DuckDuckGo. Returns list of {title, href, body}."""
    return _web_search(query, max_results)


@mcp.tool()
def search_terminal(query: str, n: int = 8) -> list[dict]:
    """Search captured terminal commands/history (SQLite + Chroma)."""
    try:
        return _search_terminal(query, n=min(max(int(n), 1), 20))
    except Exception as e:
        return [{"error": str(e)}]


# --------------------------------------------------------------------------- #
# Ops
# --------------------------------------------------------------------------- #
@mcp.tool()
def reindex(
    force: bool = False,
    limit: int | None = None,
    tenant: str | None = None,
    namespace: str | None = None,
) -> dict:
    """Re-embed memories that are unindexed or use a stale embedding model."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _store.reindex(tenant=tenant, namespace=namespace, force=force, limit=limit)
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def rebuild_index(tenant: str | None = None, namespace: str | None = None) -> dict:
    """Rebuild Chroma index for the given tenant/namespace from SQLite."""
    try:
        tenant, namespace = _scope(tenant, namespace)
        return _store.rebuild_index(tenant=tenant, namespace=namespace)
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def health(tenant: str = "personal", namespace: str = "default") -> dict:
    """Report memory store status/counts and paths."""
    try:
        return {
            "status": "ok",
            "db": str(memory_db_path()),
            "chroma_dir": _store.chroma_dir_for(),
            "counts": _store.counts(tenant=tenant, namespace=namespace),
            "pid": os.getpid(),
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


if __name__ == "__main__":
    mcp.run(transport="stdio")
