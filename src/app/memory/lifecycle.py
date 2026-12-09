"""Memory lifecycle: decay, expiry, purge and near-duplicate consolidation."""
from __future__ import annotations

import logging
import time
from typing import Any

from app.memory import store
from app.memory.db import require_scope, session

logger = logging.getLogger(__name__)


def apply_decay(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    half_life_days: float = 30.0,
    floor: float = 0.05,
    delete_below: float | None = None,
) -> dict[str, int]:
    """Reduce importance based on time since last access; optionally delete stale."""
    tenant, namespace = require_scope(tenant, namespace)
    now = time.time()
    updated = deleted = 0
    with session() as c:
        rows = c.execute(
            "SELECT id, importance, last_accessed, created_at, access_count FROM memories "
            "WHERE tenant=? AND namespace=? AND deleted_at IS NULL",
            (tenant, namespace),
        ).fetchall()
        for r in rows:
            ts = r["last_accessed"] or r["created_at"] or now
            age_days = max(0.0, (now - float(ts)) / 86400.0)
            factor = 0.5 ** (age_days / max(0.1, float(half_life_days)))
            new_imp = float(r["importance"]) * factor
            if new_imp < floor and (r["access_count"] or 0) == 0:
                if delete_below is not None and new_imp < delete_below:
                    c.execute("UPDATE memories SET deleted_at=? WHERE id=?", (now, r["id"]))
                    deleted += 1
                    continue
                new_imp = floor
            c.execute("UPDATE memories SET importance=? WHERE id=?", (new_imp, r["id"]))
            updated += 1
    return {"updated": updated, "deleted": deleted}


def expire(*, tenant: str | None = None, namespace: str | None = None, ttl_days: float = 180.0) -> dict[str, int]:
    """Soft-delete memories older than the TTL and not recently accessed."""
    tenant, namespace = require_scope(tenant, namespace)
    cutoff = time.time() - float(ttl_days) * 86400
    with session() as c:
        cur = c.execute(
            "UPDATE memories SET deleted_at=? WHERE tenant=? AND namespace=? AND deleted_at IS NULL "
            "AND created_at < ? AND (last_accessed IS NULL OR last_accessed < ?)",
            (time.time(), tenant, namespace, cutoff, cutoff),
        )
        n = cur.rowcount
    return {"expired": int(n or 0)}


def purge_deleted(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    older_than_days: float = 0.0,
) -> dict[str, int]:
    """Hard-delete soft-deleted rows (row + FTS + links + vector index)."""
    tenant, namespace = require_scope(tenant, namespace)
    cutoff = time.time() - float(older_than_days) * 86400
    with session() as c:
        rows = c.execute(
            "SELECT id FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NOT NULL "
            "AND deleted_at <= ?",
            (tenant, namespace, cutoff),
        ).fetchall()
        ids = [r["id"] for r in rows]
        for mid in ids:
            c.execute("DELETE FROM memories WHERE id=?", (mid,))
            try:
                c.execute("DELETE FROM memories_fts WHERE memory_id=?", (mid,))
            except Exception:
                pass
            try:
                c.execute("DELETE FROM memory_links WHERE src_id=? OR dst_id=?", (mid, mid))
            except Exception:
                pass
    for mid in ids:
        try:
            store.get_collection().delete(ids=[mid])
        except Exception:
            pass
    return {"purged": len(ids)}


def _merge_into(survivor_id: str, victim_id: str, tenant: str, namespace: str) -> bool:
    survivor = store.get(survivor_id, tenant=tenant, namespace=namespace)
    victim = store.get(victim_id, tenant=tenant, namespace=namespace)
    if not survivor or not victim:
        return False
    merged_tags = sorted(set(survivor.get("tags", [])) | set(victim.get("tags", [])))
    merged_meta = {**victim.get("metadata", {}), **survivor.get("metadata", {})}
    merged_meta.setdefault("merged_from", [])
    if isinstance(merged_meta["merged_from"], list):
        merged_meta["merged_from"].append(victim_id)
    store.update(
        survivor_id,
        tenant=tenant,
        namespace=namespace,
        tags=merged_tags,
        metadata=merged_meta,
        importance=max(float(survivor.get("importance", 0)), float(victim.get("importance", 0))),
    )
    from app.memory import links as links_mod

    try:
        links_mod.add_link(survivor_id, victim_id, tenant=tenant, namespace=namespace, relation="duplicate")
    except Exception:
        pass
    store.forget(victim_id, tenant=tenant, namespace=namespace)
    return True


def consolidate(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    threshold: float = 0.93,
    limit: int = 200,
) -> dict[str, int]:
    """Merge near-duplicate memories using the vector index (guarded by `limit`)."""
    tenant, namespace = require_scope(tenant, namespace)
    examined = merged = 0
    try:
        coll = store.get_collection()
    except Exception:
        return {"examined": 0, "merged": 0, "skipped": 1}

    available = coll.count()
    if available < 2:
        return {"examined": 0, "merged": 0}

    for mem in store.memories_list(tenant=tenant, namespace=namespace, limit=limit):
        mid = mem["id"]
        try:
            got = coll.get(ids=[mid], include=["embeddings"])
        except Exception:
            continue
        embs = got.get("embeddings")
        if embs is None or len(embs) == 0:
            continue
        examined += 1
        emb = list(embs[0])
        try:
            res = coll.query(
                query_embeddings=[emb],
                n_results=max(2, min(5, available)),
                where={"$and": [{"tenant": {"$eq": tenant}}, {"namespace": {"$eq": namespace}}]},
                include=["distances"],
            )
        except Exception:
            continue
        ids = (res.get("ids") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for i, other in enumerate(ids):
            if other == mid:
                continue
            score = 1.0 - float(dists[i]) if i < len(dists) else 0.0
            if score < threshold:
                continue
            survivor, victim = _order_pair(mid, other, tenant, namespace)
            if survivor and victim and _merge_into(survivor, victim, tenant, namespace):
                merged += 1
            break
    return {"examined": examined, "merged": merged}


def _order_pair(a: str, b: str, tenant: str, namespace: str) -> tuple[str | None, str | None]:
    ma = store.get(a, tenant=tenant, namespace=namespace)
    mb = store.get(b, tenant=tenant, namespace=namespace)
    if not ma or not mb:
        return None, None
    if float(ma.get("importance", 0)) >= float(mb.get("importance", 0)):
        return a, b
    return b, a
