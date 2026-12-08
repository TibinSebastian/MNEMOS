"""Enrichment: fetch a URL, extract text, optionally summarize, and remember it."""
from __future__ import annotations

import logging
import re

import httpx

from app.memory import store
from app.llm.gateway import generate_text

logger = logging.getLogger(__name__)

_SCRIPT_RE = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def fetch_url(url: str, *, timeout: float = 20.0, max_chars: int = 50000) -> str:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "MNEMOS/1.0"})
        resp.raise_for_status()
        html = resp.text
    html = _SCRIPT_RE.sub(" ", html)
    text = _TAG_RE.sub(" ", html)
    text = _WS_RE.sub(" ", text).strip()
    return text[:max_chars]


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
    tenant: str = "personal",
    namespace: str = "default",
    tags: list[str] | None = None,
    summarize_text: bool = True,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict:
    text = fetch_url(url)
    note = text
    if summarize_text:
        try:
            note = summarize(text) or text
        except Exception as e:
            logger.warning("summarize failed, storing raw text: %s", e)
    res = store.remember(
        note,
        tenant=tenant,
        namespace=namespace,
        tags=list(tags or []) + ["web"],
        source=url,
        metadata={"url": url, "enriched": True},
        importance=0.6,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
    )
    return {"id": res["id"], "url": url, "chars": len(note), "deduplicated": res.get("deduplicated", False)}
