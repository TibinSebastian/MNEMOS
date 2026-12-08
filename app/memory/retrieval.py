"""Hybrid retrieval and context assembly over the memory store.

Signals are blended: vector similarity + keyword (FTS5, LIKE fallback) + recency +
importance. Retrieval is independent from synthesis: it returns candidates with
provenance/citations; synthesis may consume them separately.
"""
from __future__ import annotations

import logging
import math
import re
import time
from typing import Any

from app.memory import store
from app.memory.db import has_fts, require_scope, session
from app.vector.embeddings import resolve_embed_model, resolve_ollama_url

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
DEFAULT_KINDS = ("episodic", "semantic", "procedural")


def _fts_query(text: str) -> str | None:
    tokens = [t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) > 1]
    if not tokens:
        return None
    return " OR ".join(f'"{t}"' for t in tokens)


def _normalize_kinds(kinds: list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    if kinds is None:
        return DEFAULT_KINDS
    out = tuple(k.strip() for k in kinds if k and k.strip())
    return out or DEFAULT_KINDS


def _kind_clause(kinds: tuple[str, ...]) -> tuple[str, list[Any]]:
    placeholders = ",".join("?" * len(kinds))
    return f" AND kind IN ({placeholders})", list(kinds)


def _keyword_rows(
    query: str,
    tenant: str,
    namespace: str,
    limit: int,
    *,
    kinds: tuple[str, ...],
    exclude_turn_id: str | None,
) -> list[dict[str, Any]]:
    q = _fts_query(query)
    kind_sql, kind_params = _kind_clause(kinds)
    exclude_sql = ""
    params_extra: list[Any] = []
    if exclude_turn_id:
        exclude_sql = " AND (turn_id IS NULL OR turn_id <> ?)"
        params_extra.append(exclude_turn_id)
    with session() as c:
        if has_fts() and q:
            try:
                rows = c.execute(
                    "SELECT m.* FROM memories_fts "
                    "JOIN memories m ON m.id = memories_fts.memory_id "
                    "WHERE memories_fts MATCH ? AND m.tenant=? AND m.namespace=? AND m.deleted_at IS NULL "
                    + kind_sql
                    + exclude_sql
                    + " ORDER BY bm25(memories_fts) LIMIT ?",
                    (q, tenant, namespace, *kind_params, *params_extra, limit),
                ).fetchall()
                return [store.row_to_dict(r) for r in rows]
            except Exception as e:
                logger.debug("fts search failed, falling back to LIKE: %s", e)
        like = f"%{query}%"
        rows = c.execute(
            "SELECT * FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NULL AND text LIKE ?"
            + kind_sql
            + exclude_sql
            + " ORDER BY updated_at DESC LIMIT ?",
            (tenant, namespace, like, *kind_params, *params_extra, limit),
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


def _fetch_rows(
    ids: list[str],
    tenant: str,
    namespace: str,
    *,
    kinds: tuple[str, ...],
    exclude_turn_id: str | None,
) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    placeholders = ",".join("?" * len(ids))
    kind_sql, kind_params = _kind_clause(kinds)
    exclude_sql = ""
    params_extra: list[Any] = []
    if exclude_turn_id:
        exclude_sql = " AND (turn_id IS NULL OR turn_id <> ?)"
        params_extra.append(exclude_turn_id)
    with session() as c:
        rows = c.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders}) AND tenant=? AND namespace=? "
            "AND deleted_at IS NULL"
            + kind_sql
            + exclude_sql,
            (*ids, tenant, namespace, *kind_params, *params_extra),
        ).fetchall()
    return {r["id"]: store.row_to_dict(r) for r in rows}


def _ts(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(value)))
    except Exception:
        return None


def recall(
    query: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    k: int = 8,
    tags: list[str] | None = None,
    kinds: list[str] | tuple[str, ...] | None = None,
    exclude_turn_id: str | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    touch: bool = True,
) -> list[dict[str, Any]]:
    tenant, namespace = require_scope(tenant, namespace)
    query = (query or "").strip()
    if not query:
        return []

    kinds_t = _normalize_kinds(kinds)
    k = max(1, min(int(k), 50))
    candidates = max(k * 4, 12)
    kw = _keyword_rows(query, tenant, namespace, candidates, kinds=kinds_t, exclude_turn_id=exclude_turn_id)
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

    rows = _fetch_rows(ids, tenant, namespace, kinds=kinds_t, exclude_turn_id=exclude_turn_id)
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
        # Unindexed rows remain recallable via FTS/LIKE; vector may be absent.
        row_tags = [t.lower() for t in row.get("tags", [])]
        if wanted and not (wanted & set(row_tags)):
            continue
        ts = row.get("last_accessed") or row.get("created_at") or now
        age_days = max(0.0, (now - float(ts)) / 86400.0)
        recency = math.exp(-age_days / 30.0)
        vs = vec_score.get(mid, 0.0)
        ks = kw_score.get(mid, 0.0)
        imp = float(row.get("importance") or 0.0)
        # Relevance gate: require lexical evidence or a strong vector match.
        if ks <= 0.0 and vs < 0.60:
            continue
        score = 0.50 * vs + 0.25 * ks + 0.15 * recency + 0.10 * imp
        scored.append(
            {
                "id": mid,
                "text": row.get("text", ""),
                "source": row.get("source"),
                "tags": row.get("tags", []),
                "kind": row.get("kind") or "semantic",
                "session_id": row.get("session_id"),
                "turn_id": row.get("turn_id"),
                "episode_id": row.get("episode_id"),
                "source_id": row.get("source_id"),
                "metadata": row.get("metadata") or {},
                "page": (row.get("metadata") or {}).get("page") if isinstance(row.get("metadata"), dict) else None,
                "created_at": row.get("created_at"),
                "created_at_iso": _ts(row.get("created_at")),
                "updated_at": row.get("updated_at"),
                "importance": imp,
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
        store.touch([r["id"] for r in top], tenant=tenant, namespace=namespace)
    return top


def build_context(
    query: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    k: int = 8,
    max_chars: int = 4000,
    kinds: list[str] | tuple[str, ...] | None = None,
    exclude_turn_id: str | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    hits = recall(
        query,
        tenant=tenant,
        namespace=namespace,
        k=k,
        kinds=kinds,
        exclude_turn_id=exclude_turn_id,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
        touch=False,
    )
    parts: list[str] = []
    citations: list[dict[str, Any]] = []
    used: list[str] = []
    seen_ids: set[str] = set()
    total = 0

    for h in hits:
        mid = h["id"]
        if mid in seen_ids:
            continue
        seen_ids.add(mid)
        n = len(citations) + 1
        header = (
            f"[{n}] id={mid}; kind={h.get('kind') or 'semantic'}; "
            f"source={h.get('source') or 'memory'}; created_at={h.get('created_at_iso') or 'unknown'}"
        )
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
                "id": mid,
                "source": h.get("source"),
                "kind": h.get("kind"),
                "created_at": h.get("created_at"),
                "created_at_iso": h.get("created_at_iso"),
                "session_id": h.get("session_id"),
                "turn_id": h.get("turn_id"),
                "episode_id": h.get("episode_id"),
                "source_id": h.get("source_id"),
                "page": h.get("page"),
                "metadata": h.get("metadata") or {},
                "tags": h.get("tags", []),
                "score": h.get("score"),
            }
        )
        used.append(mid)
        if total >= max_chars:
            break

    return {
        "context": "\n\n".join(parts),
        "citations": citations,
        "used_ids": used,
        "count": len(used),
        "items": [h for h in hits if h["id"] in set(used)],
    }
