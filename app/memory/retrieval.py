"""Hybrid retrieval and context assembly over the memory store.

Signals are blended: vector similarity + keyword (FTS5, LIKE fallback) + recency +
importance. `build_context` assembles a token-budgeted block with provenance and
citation markers for synthesis / agent consumption.
"""
from __future__ import annotations

import logging
import math
import re
import time
from typing import Any

from app.memory import store
from app.memory.db import has_fts, session
from app.vector.embeddings import resolve_embed_model, resolve_ollama_url

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def _fts_query(text: str) -> str | None:
    tokens = [t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) > 1]
    if not tokens:
        return None
    return " OR ".join(f'"{t}"' for t in tokens)


def _keyword_rows(query: str, tenant: str, namespace: str, limit: int) -> list[dict[str, Any]]:
    q = _fts_query(query)
    with session() as c:
        if has_fts() and q:
            try:
                rows = c.execute(
                    "SELECT m.* FROM memories_fts "
                    "JOIN memories m ON m.id = memories_fts.memory_id "
                    "WHERE memories_fts MATCH ? AND m.tenant=? AND m.namespace=? AND m.deleted_at IS NULL "
                    "ORDER BY bm25(memories_fts) LIMIT ?",
                    (q, tenant, namespace, limit),
                ).fetchall()
                return [store.row_to_dict(r) for r in rows]
            except Exception as e:
                logger.debug("fts search failed, falling back to LIKE: %s", e)
        like = f"%{query}%"
        rows = c.execute(
            "SELECT * FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NULL "
            "AND text LIKE ? ORDER BY updated_at DESC LIMIT ?",
            (tenant, namespace, like, limit),
        ).fetchall()
        return [store.row_to_dict(r) for r in rows]


def _vector_rows(
    query: str,
    tenant: str,
    namespace: str,
    limit: int,
    chroma_dir: str | None,
    ollama_url: str | None,
    embed_model: str | None,
) -> list[dict[str, Any]]:
    try:
        coll = store.get_collection(chroma_dir)
        count = coll.count()
        if count == 0:
            return []
        emb = store.embed_texts(
            [query],
            ollama_url=resolve_ollama_url(ollama_url),
            model=resolve_embed_model(embed_model),
        )[0]
        res = coll.query(
            query_embeddings=[emb],
            n_results=max(1, min(limit, 50, count)),
            where={"$and": [{"tenant": {"$eq": tenant}}, {"namespace": {"$eq": namespace}}]},
            include=["distances"],
        )
        ids = (res.get("ids") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        out = []
        for i, mid in enumerate(ids):
            dist = dists[i] if i < len(dists) else None
            score = max(0.0, min(1.0, 1.0 - float(dist))) if dist is not None else 0.0
            out.append({"id": mid, "vscore": score})
        return out
    except Exception as e:
        logger.warning("vector search failed: %s", e)
        return []


def _fetch_rows(ids: list[str], tenant: str, namespace: str) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    with session() as c:
        rows = c.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders}) AND tenant=? AND namespace=? "
            "AND deleted_at IS NULL",
            (*ids, tenant, namespace),
        ).fetchall()
    return {r["id"]: store.row_to_dict(r) for r in rows}


def recall(
    query: str,
    *,
    tenant: str = "personal",
    namespace: str = "default",
    k: int = 8,
    tags: list[str] | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    touch: bool = True,
) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []

    k = max(1, min(int(k), 50))
    candidates = max(k * 4, 12)
    kw = _keyword_rows(query, tenant, namespace, candidates)
    vec = _vector_rows(query, tenant, namespace, candidates, chroma_dir, ollama_url, embed_model)

    ids: list[str] = []
    seen: set[str] = set()
    for r in kw:
        if r["id"] not in seen:
            seen.add(r["id"])
            ids.append(r["id"])
    for v in vec:
        if v["id"] not in seen:
            seen.add(v["id"])
            ids.append(v["id"])
    if not ids:
        return []

    rows = _fetch_rows(ids, tenant, namespace)
    kw_score: dict[str, float] = {
        r["id"]: 1.0 - (i / max(1, len(kw))) * 0.5 for i, r in enumerate(kw)
    }
    vec_score: dict[str, float] = {v["id"]: v["vscore"] for v in vec}
    wanted = {t.strip().lower() for t in (tags or []) if t.strip()}
    now = time.time()

    scored: list[dict[str, Any]] = []
    for mid in ids:
        row = rows.get(mid)
        if not row:
            continue
        row_tags = [t.lower() for t in row.get("tags", [])]
        if wanted and not (wanted & set(row_tags)):
            continue
        ts = row.get("last_accessed") or row.get("created_at") or now
        age_days = max(0.0, (now - float(ts)) / 86400.0)
        recency = math.exp(-age_days / 30.0)
        vs = vec_score.get(mid, 0.0)
        ks = kw_score.get(mid, 0.0)
        imp = float(row.get("importance") or 0.0)
        score = 0.50 * vs + 0.25 * ks + 0.15 * recency + 0.10 * imp
        scored.append(
            {
                "id": mid,
                "text": row.get("text", ""),
                "source": row.get("source"),
                "tags": row.get("tags", []),
                "importance": imp,
                "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"),
                "score": round(score, 6),
                "signals": {
                    "vector": round(vs, 4),
                    "keyword": round(ks, 4),
                    "recency": round(recency, 4),
                    "importance": round(imp, 4),
                },
            }
        )

    scored.sort(key=lambda r: r["score"], reverse=True)
    top = scored[:k]
    if touch:
        store.touch([r["id"] for r in top])
    return top


def build_context(
    query: str,
    *,
    tenant: str = "personal",
    namespace: str = "default",
    k: int = 8,
    max_chars: int = 4000,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    hits = recall(
        query,
        tenant=tenant,
        namespace=namespace,
        k=k,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
        touch=False,
    )
    parts: list[str] = []
    citations: list[dict[str, Any]] = []
    used: list[str] = []
    total = 0

    for n, h in enumerate(hits, 1):
        header = f"[{n}] source={h.get('source') or 'memory'}; importance={float(h.get('importance') or 0):.2f}"
        block = header + "\n" + (h.get("text") or "")
        if total + len(block) > max_chars:
            remaining = max_chars - total
            if remaining <= len(header) + 20:
                break
            block = block[:remaining].rstrip() + "..."
        parts.append(block)
        total += len(block)
        citations.append(
            {
                "n": n,
                "id": h["id"],
                "source": h.get("source"),
                "tags": h.get("tags", []),
                "score": h.get("score"),
            }
        )
        used.append(h["id"])
        if total >= max_chars:
            break

    return {
        "context": "\n\n".join(parts),
        "citations": citations,
        "used_ids": used,
        "count": len(used),
    }
