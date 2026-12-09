"""Episodic memory: session turns + episode summaries.

SQLite is the source of truth. Turn rows are persisted transactionally, then
indexed best-effort (same pattern as the memory store).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

from app.config.settings import settings
from app.llm.gateway import generate_text
from app.memory import store
from app.memory.db import require_scope, session
from app.memory.redact import redact

SUMMARY_SYSTEM = (
    "Summarize the conversation episode into a compact factual memory. "
    "Include key decisions, preferences, outcomes, and unresolved items. "
    "No preamble."
)


def _now() -> float:
    return time.time()


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _hash(tenant: str, namespace: str, turn_id: str, role: str, text: str) -> str:
    import hashlib

    payload = f"{tenant}|{namespace}|{turn_id}|{role}|{_norm(text)}".encode("utf-8", "ignore")
    return hashlib.sha256(payload).hexdigest()


def _row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    try:
        d["metadata"] = json.loads(d.get("metadata") or "{}")
    except Exception:
        d["metadata"] = {}
    return d


def _episode_row(conn: Any, tenant: str, namespace: str, episode_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM episodes WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
        (episode_id, tenant, namespace),
    ).fetchone()
    return _row_to_dict(row) if row else None


def _open_episode_row(conn: Any, tenant: str, namespace: str, session_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM episodes WHERE tenant=? AND namespace=? AND session_id=? "
        "AND ended_at IS NULL AND deleted_at IS NULL ORDER BY started_at DESC LIMIT 1",
        (tenant, namespace, session_id),
    ).fetchone()
    return _row_to_dict(row) if row else None


def _turn_row(conn: Any, tenant: str, namespace: str, turn_id: str, role: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM memories WHERE tenant=? AND namespace=? AND turn_id=? AND COALESCE(role,'')=? "
        "AND deleted_at IS NULL",
        (tenant, namespace, turn_id, role),
    ).fetchone()
    return store.row_to_dict(row) if row else None


def _insert_turn(
    conn: Any,
    *,
    tenant: str,
    namespace: str,
    session_id: str,
    turn_id: str,
    episode_id: str,
    role: str,
    text: str,
    source: str,
    importance: float,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    existing = _turn_row(conn, tenant, namespace, turn_id, role)
    if existing:
        return {"id": existing["id"], "deduplicated": True, "text": existing["text"]}

    safe = redact((text or "").strip())
    was_redacted = safe != (text or "").strip()
    mem_id = str(uuid.uuid4())
    now = _now()
    meta = dict(metadata or {})
    meta.update({"turn_id": turn_id, "role": role, "session_id": session_id, "episode_id": episode_id})
    content_hash = _hash(tenant, namespace, turn_id, role, safe)
    model = store.resolve_embed_model(None)
    conn.execute(
        "INSERT INTO memories("
        "id, tenant, namespace, text, source, tags, metadata, importance, content_hash, "
        "embedding_model, indexed, redacted, created_at, updated_at, access_count, last_accessed, deleted_at, "
        "kind, role, session_id, turn_id, episode_id, source_id, confidence, valid_from, valid_to, salience"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,0,?,?,?,0,NULL,NULL,?,?,?,?,?,?,?,NULL,NULL,NULL)",
        (
            mem_id,
            tenant,
            namespace,
            safe,
            source or "chat",
            "episodic",
            json.dumps(meta, default=str),
            float(importance),
            content_hash,
            model,
            int(was_redacted),
            now,
            now,
            "episodic",
            role,
            session_id,
            turn_id,
            episode_id,
            None,
            1.0,
        ),
    )
    store._fts_insert(conn, mem_id, safe, "episodic")
    return {"id": mem_id, "deduplicated": False, "text": safe, "created_at": now}


def _index_memory(mem_id: str, *, chroma_dir: str | None = None, ollama_url: str | None = None, embed_model: str | None = None) -> None:
    with session() as c:
        row = c.execute("SELECT * FROM memories WHERE id=? AND deleted_at IS NULL", (mem_id,)).fetchone()
        if not row:
            return
        d = store.row_to_dict(row)
    store._sync_index(
        mem_id,
        d["text"],
        d,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        model=store.resolve_embed_model(embed_model),
    )


def get_or_create_episode(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    session_id: str | None = None,
    episode_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    if not (session_id or "").strip():
        raise ValueError("session_id is required")
    with session(db_path) as conn:
        if episode_id:
            existing = _episode_row(conn, tenant, namespace, episode_id)
            if existing:
                return existing
        existing = _open_episode_row(conn, tenant, namespace, session_id)
        if existing:
            return existing
        eid = episode_id or str(uuid.uuid4())
        now = _now()
        conn.execute(
            "INSERT INTO episodes(id, tenant, namespace, session_id, started_at, ended_at, turn_count, summary_memory_id, metadata, deleted_at) "
            "VALUES (?,?,?,?,?,NULL,0,NULL,?,NULL)",
            (eid, tenant, namespace, session_id, now, json.dumps(metadata or {}, default=str)),
        )
        row = conn.execute("SELECT * FROM episodes WHERE id=?", (eid,)).fetchone()
        return _row_to_dict(row)
def commit_turn(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    session_id: str | None = None,
    turn_id: str | None = None,
    user_text: str,
    assistant_text: str,
    episode_id: str | None = None,
    user_metadata: dict[str, Any] | None = None,
    assistant_metadata: dict[str, Any] | None = None,
    source: str = "chat",
    importance: float = 0.5,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    summarize: bool = True,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    if not (session_id or "").strip():
        raise ValueError("session_id is required")
    if not (turn_id or "").strip():
        raise ValueError("turn_id is required")
    user_text = (user_text or "").strip()
    assistant_text = (assistant_text or "").strip()
    if not user_text or not assistant_text:
        raise ValueError("complete user and assistant turns are required")

    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id) if episode_id else None
        if ep is None:
            ep = _open_episode_row(conn, tenant, namespace, session_id)
        if ep is None:
            ep_id = episode_id or str(uuid.uuid4())
            now = _now()
            conn.execute(
                "INSERT INTO episodes(id, tenant, namespace, session_id, started_at, ended_at, turn_count, summary_memory_id, metadata, deleted_at) "
                "VALUES (?,?,?,?,?,NULL,0,NULL,?,NULL)",
                (ep_id, tenant, namespace, session_id, now, json.dumps({}, default=str)),
            )
            ep = _episode_row(conn, tenant, namespace, ep_id)
        assert ep is not None
        ep_id = ep["id"]

        existing_user = _turn_row(conn, tenant, namespace, turn_id, "user")
        existing_asst = _turn_row(conn, tenant, namespace, turn_id, "assistant")
        if existing_user and existing_asst:
            return {
                "episode_id": ep_id,
                "turn_id": turn_id,
                "deduplicated": True,
                "user_memory_id": existing_user["id"],
                "assistant_memory_id": existing_asst["id"],
            }

        user_res = _insert_turn(
            conn,
            tenant=tenant,
            namespace=namespace,
            session_id=session_id,
            turn_id=turn_id,
            episode_id=ep_id,
            role="user",
            text=user_text,
            source=source,
            importance=importance,
            metadata=user_metadata,
        )
        asst_res = _insert_turn(
            conn,
            tenant=tenant,
            namespace=namespace,
            session_id=session_id,
            turn_id=turn_id,
            episode_id=ep_id,
            role="assistant",
            text=assistant_text,
            source=source,
            importance=importance,
            metadata=assistant_metadata,
        )
        if not (user_res.get("deduplicated") and asst_res.get("deduplicated")):
            conn.execute(
                "UPDATE episodes SET turn_count = turn_count + 1 WHERE id=? AND tenant=? AND namespace=?",
                (ep_id, tenant, namespace),
            )
        ep = _episode_row(conn, tenant, namespace, ep_id)
        turn_count = int((ep or {}).get("turn_count") or 0)

    _index_memory(user_res["id"], chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)
    _index_memory(asst_res["id"], chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)

    summary = None
    every = max(1, int(settings.memory.episode_summary_every))
    if summarize and turn_count > 0 and turn_count % every == 0:
        summary = summarize_episode(
            tenant=tenant,
            namespace=namespace,
            episode_id=ep_id,
            chroma_dir=chroma_dir,
            ollama_url=ollama_url,
            embed_model=embed_model,
            db_path=db_path,
        )

    return {
        "episode_id": ep_id,
        "turn_id": turn_id,
        "deduplicated": False,
        "user_memory_id": user_res["id"],
        "assistant_memory_id": asst_res["id"],
        "turn_count": turn_count,
        "summary": summary,
    }
def _episode_turns(conn: Any, tenant: str, namespace: str, episode_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, role, text, created_at, turn_id FROM memories "
        "WHERE tenant=? AND namespace=? AND episode_id=? AND kind='episodic' AND deleted_at IS NULL "
        "ORDER BY created_at ASC",
        (tenant, namespace, episode_id),
    ).fetchall()
    return [dict(r) for r in rows]


def _has_complete_turns(turns: list[dict[str, Any]]) -> bool:
    by_turn: dict[str, set[str]] = {}
    for t in turns:
        tid = str(t.get("turn_id") or "")
        role = str(t.get("role") or "")
        if not tid:
            continue
        by_turn.setdefault(tid, set()).add(role)
    return bool(by_turn) and all({"user", "assistant"} <= roles for roles in by_turn.values())


def summarize_episode(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    episode_id: str | None = None,
    force: bool = False,
    max_chars: int = 4000,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    if not (episode_id or "").strip():
        raise ValueError("episode_id is required")

    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id)
        if not ep:
            raise ValueError("episode not found")
        turns = _episode_turns(conn, tenant, namespace, episode_id)
        if not turns:
            return {"episode_id": episode_id, "skipped": "no_turns"}
        if not _has_complete_turns(turns):
            return {"episode_id": episode_id, "skipped": "incomplete_turns"}

        if ep.get("summary_memory_id") and not force:
            existing = conn.execute(
                "SELECT id FROM memories WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
                (ep["summary_memory_id"], tenant, namespace),
            ).fetchone()
            if existing:
                return {"episode_id": episode_id, "summary_memory_id": ep["summary_memory_id"], "deduplicated": True}

        lines = []
        total = 0
        for t in turns:
            line = f"{t['role']}: {t['text']}".strip()
            if total + len(line) > max_chars:
                break
            lines.append(line)
            total += len(line)
        transcript = "\n".join(lines)

    # Generate outside DB transaction.
    summary_text = (generate_text(system_prompt=SUMMARY_SYSTEM, user_message=transcript, history=None) or "").strip()
    if not summary_text:
        return {"episode_id": episode_id, "skipped": "empty_summary"}

    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id)
        if not ep:
            raise ValueError("episode not found")
        if ep.get("summary_memory_id") and not force:
            existing = conn.execute(
                "SELECT id FROM memories WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
                (ep["summary_memory_id"], tenant, namespace),
            ).fetchone()
            if existing:
                return {"episode_id": episode_id, "summary_memory_id": ep["summary_memory_id"], "deduplicated": True}

        safe = redact(summary_text)
        now = _now()
        meta = {
            "episode_id": episode_id,
            "session_id": ep.get("session_id"),
            "turn_count": ep.get("turn_count"),
            "kind": "episode_summary",
        }
        content_hash = _hash(tenant, namespace, episode_id, "summary", safe)
        row = conn.execute(
            "SELECT * FROM memories WHERE tenant=? AND namespace=? AND kind='semantic' AND content_hash=? AND deleted_at IS NULL",
            (tenant, namespace, content_hash),
        ).fetchone()
        if row:
            mem_id = row["id"]
            dedup = True
        else:
            mem_id = str(uuid.uuid4())
            model = store.resolve_embed_model(embed_model)
            conn.execute(
                "INSERT INTO memories("
                "id, tenant, namespace, text, source, tags, metadata, importance, content_hash, "
                "embedding_model, indexed, redacted, created_at, updated_at, access_count, last_accessed, deleted_at, "
                "kind, role, session_id, turn_id, episode_id, source_id, confidence, valid_from, valid_to, salience"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,0,?,?,?,0,NULL,NULL,?,?,?,NULL,?,NULL,1.0,NULL,NULL,NULL)",
                (
                    mem_id,
                    tenant,
                    namespace,
                    safe,
                    f"episode:{episode_id}",
                    "episode,summary",
                    json.dumps(meta, default=str),
                    0.7,
                    content_hash,
                    model,
                    int(safe != summary_text),
                    now,
                    now,
                    "semantic",
                    "summary",
                    ep.get("session_id"),
                    episode_id,
                ),
            )
            store._fts_insert(conn, mem_id, safe, "episode,summary")
            dedup = False
        conn.execute(
            "UPDATE episodes SET summary_memory_id=?, metadata=? WHERE id=? AND tenant=? AND namespace=?",
            (
                mem_id,
                json.dumps({**(ep.get("metadata") or {}), "summary_memory_id": mem_id}, default=str),
                episode_id,
                tenant,
                namespace,
            ),
        )

    _index_memory(mem_id, chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)
    return {"episode_id": episode_id, "summary_memory_id": mem_id, "deduplicated": dedup}
def close_episode(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    episode_id: str | None = None,
    summarize: bool = True,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    if not (episode_id or "").strip():
        raise ValueError("episode_id is required")
    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id)
        if not ep:
            raise ValueError("episode not found")
        if ep.get("ended_at") is None:
            conn.execute(
                "UPDATE episodes SET ended_at=? WHERE id=? AND tenant=? AND namespace=? AND ended_at IS NULL",
                (_now(), episode_id, tenant, namespace),
            )
    summary = None
    if summarize:
        summary = summarize_episode(
            tenant=tenant,
            namespace=namespace,
            episode_id=episode_id,
            chroma_dir=chroma_dir,
            ollama_url=ollama_url,
            embed_model=embed_model,
            db_path=db_path,
        )
    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id)
    return {"episode_id": episode_id, "closed": True, "summary": summary, "episode": ep}


def delete_episode(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    episode_id: str | None = None,
    hard: bool = False,
    chroma_dir: str | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    if not (episode_id or "").strip():
        raise ValueError("episode_id is required")

    with session(db_path) as conn:
        ep = _episode_row(conn, tenant, namespace, episode_id)
        if not ep:
            return {"found": False, "episode_id": episode_id, "deleted_memories": 0}
        rows = conn.execute(
            "SELECT id FROM memories WHERE tenant=? AND namespace=? AND episode_id=?",
            (tenant, namespace, episode_id),
        ).fetchall()
        ids = [r["id"] for r in rows]
        now = _now()
        if hard:
            for mid in ids:
                conn.execute("DELETE FROM memories WHERE id=? AND tenant=? AND namespace=?", (mid, tenant, namespace))
                store._fts_delete(conn, mid)
            conn.execute("DELETE FROM episodes WHERE id=? AND tenant=? AND namespace=?", (episode_id, tenant, namespace))
        else:
            conn.execute(
                "UPDATE memories SET deleted_at=?, indexed=0 WHERE tenant=? AND namespace=? AND episode_id=? AND deleted_at IS NULL",
                (now, tenant, namespace, episode_id),
            )
            for mid in ids:
                store._fts_delete(conn, mid)
            conn.execute(
                "UPDATE episodes SET deleted_at=?, ended_at=COALESCE(ended_at, ?) WHERE id=? AND tenant=? AND namespace=?",
                (now, now, episode_id, tenant, namespace),
            )

    for mid in ids:
        try:
            store.get_collection(chroma_dir).delete(ids=[mid])
        except Exception:
            pass
    return {"found": True, "episode_id": episode_id, "deleted_memories": len(ids), "hard": hard}


def apply_episode_retention(
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    retention_days: int | None = None,
    hard: bool = False,
    chroma_dir: str | None = None,
    db_path: Any = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    days = int(settings.memory.episodic_retention_days if retention_days is None else retention_days)
    cutoff = _now() - days * 86400
    with session(db_path) as conn:
        rows = conn.execute(
            "SELECT id FROM episodes WHERE tenant=? AND namespace=? AND deleted_at IS NULL AND started_at < ?",
            (tenant, namespace, cutoff),
        ).fetchall()
        episode_ids = [r["id"] for r in rows]
    deleted = 0
    for eid in episode_ids:
        res = delete_episode(
            tenant=tenant,
            namespace=namespace,
            episode_id=eid,
            hard=hard,
            chroma_dir=chroma_dir,
            db_path=db_path,
        )
        deleted += int(bool(res.get("found")))
    return {"episodes_deleted": deleted, "retention_days": days}
