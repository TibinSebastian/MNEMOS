"""Core memory store: SQLite is the source of truth, Chroma is a rebuildable index.

Rows carry tenant/namespace scope, content-hash dedup, importance, access stats,
embedding-model provenance and soft-delete. Writes persist to SQLite first; the
vector index is synced best-effort (a failed embed leaves `indexed=0` so `reindex`
can catch up).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb

from app.memory.db import require_scope, session
from app.memory.redact import redact
from app.vector.embeddings import (
    default_chroma_dir,
    embed_texts,
    resolve_embed_model,
    resolve_ollama_url,
)

logger = logging.getLogger(__name__)

COLLECTION_NAME = "memories"


# --------------------------------------------------------------------------- #
# Chroma helpers
# --------------------------------------------------------------------------- #
def chroma_dir_for(chroma_dir: str | None = None) -> str:
    path = chroma_dir or os.environ.get("CHROMA_DIR") or default_chroma_dir()
    Path(path).mkdir(parents=True, exist_ok=True)
    return path


@lru_cache(maxsize=4)
def get_collection(chroma_dir: str | None = None):
    client = chromadb.PersistentClient(path=chroma_dir_for(chroma_dir))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def _chroma_meta(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "tenant": d.get("tenant") or "personal",
        "namespace": d.get("namespace") or "default",
        "source": d.get("source") or "",
        "kind": d.get("kind") or "semantic",
        "tags": ",".join(d.get("tags") or []),
        "importance": float(d.get("importance") or 0.0),
        "created_at": float(d.get("created_at") or 0.0),
        "updated_at": float(d.get("updated_at") or 0.0),
        "embedding_model": d.get("embedding_model") or "",
        "content_hash": d.get("content_hash") or "",
        "source_id": d.get("source_id") or "",
    }


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _now() -> float:
    return time.time()


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _hash(tenant: str, namespace: str, text: str) -> str:
    payload = f"{tenant}|{namespace}|{_norm(text)}".encode("utf-8", "ignore")
    return hashlib.sha256(payload).hexdigest()


def _clamp_importance(value: float) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except Exception:
        return 0.5


def _merge_tags(existing_csv: str | None, new: list[str] | None) -> list[str]:
    out = [t for t in (existing_csv or "").split(",") if t]
    for t in new or []:
        if t and t not in out:
            out.append(t)
    return out


def _merge_meta(existing_json: str | None, new: dict[str, Any] | None) -> dict[str, Any]:
    try:
        base = json.loads(existing_json or "{}")
    except Exception:
        base = {}
    base.update(new or {})
    return base


def row_to_dict(row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = [t for t in (d.get("tags") or "").split(",") if t]
    try:
        d["metadata"] = json.loads(d.get("metadata") or "{}")
    except Exception:
        d["metadata"] = {}
    d["indexed"] = bool(d.get("indexed"))
    d["redacted"] = bool(d.get("redacted"))
    return d


def _fts_insert(c, mid: str, text: str, tags_csv: str) -> None:
    try:
        c.execute("INSERT INTO memories_fts(memory_id, text, tags) VALUES (?,?,?)", (mid, text, tags_csv))
    except Exception:
        pass


def _fts_delete(c, mid: str) -> None:
    try:
        c.execute("DELETE FROM memories_fts WHERE memory_id=?", (mid,))
    except Exception:
        pass


def _fts_update(c, mid: str, text: str, tags_csv: str) -> None:
    _fts_delete(c, mid)
    _fts_insert(c, mid, text, tags_csv)


def _sync_index(
    mem_id: str,
    text: str,
    row: dict[str, Any],
    *,
    chroma_dir: str | None,
    ollama_url: str | None,
    model: str,
) -> bool:
    try:
        emb = embed_texts([text], ollama_url=resolve_ollama_url(ollama_url), model=model)[0]
        get_collection(chroma_dir).upsert(
            ids=[mem_id],
            embeddings=[emb],
            documents=[text],
            metadatas=[_chroma_meta(row)],
        )
        with session() as c:
            c.execute(
                "UPDATE memories SET indexed=1, embedding_model=? WHERE id=?",
                (model, mem_id),
            )
        return True
    except Exception as e:
        logger.warning("index sync failed for %s: %s", mem_id, e)
        return False


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def remember(
    text: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    tags: list[str] | None = None,
    source: str = "",
    metadata: dict[str, Any] | None = None,
    importance: float = 0.5,
    do_redact: bool = True,
    kind: str = "semantic",
    session_id: str | None = None,
    turn_id: str | None = None,
    episode_id: str | None = None,
    source_id: str | None = None,
    confidence: float = 1.0,
    salience: float | None = None,
    valid_from: float | None = None,
    valid_to: float | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    """Persist a memory (deduped by content hash) and sync the vector index."""
    tenant, namespace = require_scope(tenant, namespace)
    raw = (text or "").strip()
    if not raw:
        raise ValueError("text is required")

    safe = redact(raw) if do_redact else raw
    was_redacted = safe != raw
    h = _hash(tenant, namespace, safe)
    now = _now()
    imp = _clamp_importance(importance)
    tags_list = [t.strip() for t in (tags or []) if t and t.strip()]
    meta_json = json.dumps(metadata or {}, default=str)
    model = resolve_embed_model(embed_model)

    deduplicated = False
    with session() as c:
        existing = c.execute(
            "SELECT * FROM memories WHERE tenant=? AND namespace=? AND content_hash=? AND deleted_at IS NULL",
            (tenant, namespace, h),
        ).fetchone()

        if existing:
            mem_id = existing["id"]
            merged_tags = _merge_tags(existing["tags"], tags_list)
            merged_meta = _merge_meta(existing["metadata"], metadata)
            c.execute(
                "UPDATE memories SET tags=?, metadata=?, importance=?, updated_at=?, "
                "source=CASE WHEN ?<>'' THEN ? ELSE source END, "
                "source_id=COALESCE(?, source_id), kind=COALESCE(NULLIF(?,''), kind), "
                "session_id=COALESCE(?, session_id), episode_id=COALESCE(?, episode_id) "
                "WHERE id=?",
                (
                    ",".join(merged_tags),
                    json.dumps(merged_meta, default=str),
                    max(float(existing["importance"]), imp),
                    now,
                    source,
                    source,
                    source_id,
                    kind,
                    session_id,
                    episode_id,
                    mem_id,
                ),
            )
            _fts_update(c, mem_id, existing["text"], ",".join(merged_tags))
            deduplicated = True
        else:
            mem_id = str(uuid.uuid4())
            c.execute(
                "INSERT INTO memories(id, tenant, namespace, text, source, tags, metadata, "
                "importance, content_hash, embedding_model, indexed, redacted, created_at, updated_at, "
                "kind, session_id, turn_id, episode_id, source_id, confidence, valid_from, valid_to, salience) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    mem_id,
                    tenant,
                    namespace,
                    safe,
                    source or "",
                    ",".join(tags_list),
                    meta_json,
                    imp,
                    h,
                    model,
                    int(was_redacted),
                    now,
                    now,
                    kind or "semantic",
                    session_id,
                    turn_id,
                    episode_id,
                    source_id,
                    float(confidence),
                    valid_from,
                    valid_to,
                    salience,
                ),
            )
            _fts_insert(c, mem_id, safe, ",".join(tags_list))

        row = c.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
        result = row_to_dict(row)

    result["deduplicated"] = deduplicated
    result["indexed"] = _sync_index(mem_id, result["text"], result, chroma_dir=chroma_dir, ollama_url=ollama_url, model=model)
    return result


def get(memory_id: str, *, tenant: str | None = None, namespace: str | None = None) -> dict[str, Any] | None:
    tenant, namespace = require_scope(tenant, namespace)
    with session() as c:
        row = c.execute(
            "SELECT * FROM memories WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
            (memory_id, tenant, namespace),
        ).fetchone()
        return row_to_dict(row) if row else None


def update(
    memory_id: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    text: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    importance: float | None = None,
    do_redact: bool = True,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any] | None:
    tenant, namespace = require_scope(tenant, namespace)
    model = resolve_embed_model(embed_model)
    with session() as c:
        row = c.execute(
            "SELECT * FROM memories WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
            (memory_id, tenant, namespace),
        ).fetchone()
        if not row:
            return None

        new_text = row["text"]
        was_redacted = bool(row["redacted"])
        if text is not None:
            raw = (text or "").strip()
            safe = redact(raw) if do_redact else raw
            was_redacted = was_redacted or (safe != raw)
            new_text = safe

        new_tags = _merge_tags(row["tags"], tags) if tags is not None else [
            t for t in (row["tags"] or "").split(",") if t
        ]
        new_meta = (
            _merge_meta(row["metadata"], metadata)
            if metadata is not None
            else json.loads(row["metadata"] or "{}")
        )
        new_imp = _clamp_importance(importance) if importance is not None else float(row["importance"])
        new_hash = _hash(tenant, namespace, new_text)

        try:
            c.execute(
                "UPDATE memories SET text=?, tags=?, metadata=?, importance=?, content_hash=?, "
                "updated_at=?, redacted=?, indexed=0 WHERE id=?",
                (
                    new_text,
                    ",".join(new_tags),
                    json.dumps(new_meta, default=str),
                    new_imp,
                    new_hash,
                    _now(),
                    int(was_redacted),
                    memory_id,
                ),
            )
        except Exception as e:
            raise ValueError(f"update conflicts with an existing memory: {e}") from e
        _fts_update(c, memory_id, new_text, ",".join(new_tags))
        updated = c.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        result = row_to_dict(updated)

    result["indexed"] = _sync_index(
        memory_id, result["text"], result, chroma_dir=chroma_dir, ollama_url=ollama_url, model=model
    )
    return result


def forget(
    memory_id: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    hard: bool = False,
    chroma_dir: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    with session() as c:
        row = c.execute(
            "SELECT id FROM memories WHERE id=? AND tenant=? AND namespace=?",
            (memory_id, tenant, namespace),
        ).fetchone()
        if not row:
            return {"found": False, "deleted": 0, "id": memory_id}
        if hard:
            c.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        else:
            c.execute("UPDATE memories SET deleted_at=?, indexed=0 WHERE id=?", (_now(), memory_id))
        _fts_delete(c, memory_id)

    try:
        get_collection(chroma_dir).delete(ids=[memory_id])
    except Exception:
        pass
    return {"found": True, "deleted": 1, "id": memory_id, "hard": hard}


def memories_list(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    limit: int = 20,
    offset: int = 0,
    include_deleted: bool = False,
) -> list[dict[str, Any]]:
    tenant, namespace = require_scope(tenant, namespace)
    where = "tenant=? AND namespace=?"
    params: list[Any] = [tenant, namespace]
    if not include_deleted:
        where += " AND deleted_at IS NULL"
    with session() as c:
        rows = c.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (*params, max(1, min(int(limit), 500)), max(0, int(offset))),
        ).fetchall()
    return [row_to_dict(r) for r in rows]


def touch(memory_ids: list[str], *, tenant: str | None = None, namespace: str | None = None) -> None:
    if not memory_ids:
        return
    tenant, namespace = require_scope(tenant, namespace)
    now = _now()
    with session() as c:
        c.executemany(
            "UPDATE memories SET access_count=access_count+1, last_accessed=? "
            "WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
            [(now, mid, tenant, namespace) for mid in memory_ids],
        )


def reindex(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    force: bool = False,
    limit: int | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    model = resolve_embed_model(embed_model)
    where = "deleted_at IS NULL AND tenant=? AND namespace=?"
    params: list[Any] = [tenant, namespace]
    if not force:
        where += " AND (indexed=0 OR embedding_model IS NULL OR embedding_model<>?)"
        params.append(model)
    sql = f"SELECT * FROM memories WHERE {where} ORDER BY updated_at ASC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with session() as c:
        rows = c.execute(sql, params).fetchall()

    indexed = failed = 0
    for r in rows:
        d = row_to_dict(r)
        ok = _sync_index(d["id"], d["text"], d, chroma_dir=chroma_dir, ollama_url=ollama_url, model=model)
        indexed += int(ok)
        failed += int(not ok)
    return {"candidates": len(rows), "indexed": indexed, "failed": failed, "model": model}


def rebuild_index(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    """Rebuild Chroma for one tenant/namespace from SQLite (source of truth)."""
    tenant, namespace = require_scope(tenant, namespace)
    model = resolve_embed_model(embed_model)
    with session() as c:
        rows = c.execute(
            "SELECT * FROM memories WHERE deleted_at IS NULL AND tenant=? AND namespace=? ORDER BY updated_at ASC",
            (tenant, namespace),
        ).fetchall()
    mems = [row_to_dict(r) for r in rows]
    ids = [m["id"] for m in mems]

    coll = get_collection(chroma_dir)
    # Delete only this scope's indexed records.
    try:
        existing = coll.get(where={"$and": [{"tenant": {"$eq": tenant}}, {"namespace": {"$eq": namespace}}]})
        existing_ids = list(existing.get("ids") or [])
        if existing_ids:
            coll.delete(ids=existing_ids)
    except Exception:
        # Fall back to known IDs only (never wipe collection).
        if ids:
            try:
                coll.delete(ids=ids)
            except Exception:
                pass

    with session() as c:
        c.execute(
            "UPDATE memories SET indexed=0 WHERE tenant=? AND namespace=? AND deleted_at IS NULL",
            (tenant, namespace),
        )

    indexed = failed = 0
    for m in mems:
        ok = _sync_index(m["id"], m["text"], m, chroma_dir=chroma_dir, ollama_url=ollama_url, model=model)
        indexed += int(ok)
        failed += int(not ok)
    return {"scope": {"tenant": tenant, "namespace": namespace}, "rebuilt": len(mems), "indexed": indexed, "failed": failed, "model": model}


def counts(*, tenant: str | None = None, namespace: str | None = None) -> dict[str, int]:
    tenant, namespace = require_scope(tenant, namespace)
    with session() as c:
        total = c.execute(
            "SELECT COUNT(*) FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NULL",
            (tenant, namespace),
        ).fetchone()[0]
        indexed = c.execute(
            "SELECT COUNT(*) FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NULL AND indexed=1",
            (tenant, namespace),
        ).fetchone()[0]
        deleted = c.execute(
            "SELECT COUNT(*) FROM memories WHERE tenant=? AND namespace=? AND deleted_at IS NOT NULL",
            (tenant, namespace),
        ).fetchone()[0]
    return {"total": total, "indexed": indexed, "unindexed": total - indexed, "deleted": deleted}
