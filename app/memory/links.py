"""Relationship graph over memories (stored in SQLite).

Lets the agent link related memories (e.g. a project to the commands and docs about
it) and traverse neighborhoods. No graph database needed at this scale.
"""
from __future__ import annotations

import time
from typing import Any

from app.memory import store
from app.memory.db import require_scope, session


def _exists(c, memory_id: str, tenant: str, namespace: str) -> bool:
    return (
        c.execute(
            "SELECT 1 FROM memories WHERE id=? AND tenant=? AND namespace=? AND deleted_at IS NULL",
            (memory_id, tenant, namespace),
        ).fetchone()
        is not None
    )


def add_link(
    src_id: str,
    dst_id: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    relation: str = "related",
    weight: float = 1.0,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    with session() as c:
        if not _exists(c, src_id, tenant, namespace):
            raise ValueError(f"source memory not found: {src_id}")
        if not _exists(c, dst_id, tenant, namespace):
            raise ValueError(f"target memory not found: {dst_id}")
        c.execute(
            "INSERT INTO memory_links(src_id, dst_id, relation, weight, tenant, namespace, created_at) "
            "VALUES (?,?,?,?,?,?,?) ON CONFLICT(src_id, dst_id, relation) DO UPDATE SET weight=excluded.weight",
            (src_id, dst_id, relation, float(weight), tenant, namespace, time.time()),
        )
    return {"src": src_id, "dst": dst_id, "relation": relation, "weight": float(weight)}


def neighbors(
    memory_id: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    direction: str = "both",
    relation: str | None = None,
) -> list[dict[str, Any]]:
    tenant, namespace = require_scope(tenant, namespace)
    where = ["tenant=?", "namespace=?"]
    params: list[Any] = [tenant, namespace]
    if direction == "out":
        where.append("src_id=?")
        params.append(memory_id)
    elif direction == "in":
        where.append("dst_id=?")
        params.append(memory_id)
    else:
        where.append("(src_id=? OR dst_id=?)")
        params.extend([memory_id, memory_id])
    if relation:
        where.append("relation=?")
        params.append(relation)

    with session() as c:
        links = c.execute(
            f"SELECT * FROM memory_links WHERE {' AND '.join(where)} LIMIT 200", params
        ).fetchall()

    out: list[dict[str, Any]] = []
    for link in links:
        other = link["dst_id"] if link["src_id"] == memory_id else link["src_id"]
        node = store.get(other, tenant=tenant, namespace=namespace)
        if not node:
            continue
        out.append(
            {
                "id": other,
                "relation": link["relation"],
                "weight": link["weight"],
                "direction": "out" if link["src_id"] == memory_id else "in",
                "text": (node.get("text") or "")[:200],
                "source": node.get("source"),
            }
        )
    return out


def traverse(
    memory_id: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    depth: int = 2,
    relation: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    depth = max(1, min(int(depth), 4))
    visited = {memory_id}
    frontier = [memory_id]
    edges: list[dict[str, str]] = []

    for _ in range(depth):
        nxt: list[str] = []
        for node in frontier:
            for nb in neighbors(node, tenant=tenant, namespace=namespace, relation=relation):
                edges.append({"src": node, "dst": nb["id"], "relation": nb["relation"]})
                if nb["id"] not in visited:
                    visited.add(nb["id"])
                    nxt.append(nb["id"])
        frontier = nxt
        if not frontier:
            break

    nodes = []
    for mid in visited:
        node = store.get(mid, tenant=tenant, namespace=namespace)
        if node:
            nodes.append({"id": mid, "text": (node.get("text") or "")[:200], "source": node.get("source")})
    return {"count": len(nodes), "nodes": nodes, "edges": edges}
