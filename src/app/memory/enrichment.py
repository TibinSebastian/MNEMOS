"""Enrichment: fetch a URL, summarize, and ingest through unified ingestion."""
from __future__ import annotations

import logging

import httpx

from app.llm.gateway import generate_text
from app.memory import ingest
from app.memory.db import require_scope

logger = logging.getLogger(__name__)


def fetch_url(url: str, *, timeout: float = 20.0, max_chars: int = 50000) -> str:
    """Fetch URL and extract readable text (routes through unified ingestion loader)."""
    return ingest.fetch_url_text(url, timeout=timeout, max_chars=max_chars)


def summarize(text: str, *, max_chars: int = 4000) -> str:
    system = (
        "You summarize web content into a compact, factual note (<=120 words). "
        "No preamble, no markdown headers."
    )
    out = generate_text(system_prompt=system, user_message=text[:12000], history=None)
    return (out or "").strip()[:max_chars]


def enrich_url(
    url: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    tags: list[str] | None = None,
    summarize_text: bool = True,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict:
    tenant, namespace = require_scope(tenant, namespace)
    text = fetch_url(url)
    note = text
    if summarize_text:
        try:
            note = summarize(text) or text
        except Exception as e:
            logger.warning("summarize failed, storing raw text: %s", e)
    res = ingest.ingest_text(
        note,
        tenant=tenant,
        namespace=namespace,
        source=url,
        uri=url,
        kind="web",
        tags=list(tags or []) + ["web", "enriched"],
        metadata={"url": url, "enriched": True, "summarized": bool(summarize_text)},
        importance=0.6,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
    )
    return {
        "url": url,
        "source_id": res.get("source_id"),
        "ids": res.get("ids", []),
        "chunks": res.get("chunks", 0),
        "deduplicated": bool(res.get("deduplicated")) or res.get("new", 0) == 0,
        "status": res.get("status"),
    }
