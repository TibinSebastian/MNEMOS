"""Index and semantically search `terminal_commands` (SQLite) in ChromaDB.

SQLite remains the primary/structured store; ChromaDB stores embeddings + metadata
for semantic retrieval ("based on need"). IDs are keyed by `cmd_norm` so updates
(dedup/last_used/use_count) upsert cleanly.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

import chromadb

from .embeddings import default_chroma_dir, embed_texts, resolve_embed_model, resolve_ollama_url

COLLECTION_NAME = "terminal_commands"


def _capture_db_path() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(os.environ.get("CHATAGENT_DB", str(Path(xdg) / "chatAgent/capture.db")))


def _chroma_dir(chroma_dir: str | None = None) -> str:
    path = chroma_dir or os.environ.get("CHROMA_DIR") or default_chroma_dir()
    Path(path).mkdir(parents=True, exist_ok=True)
    return path


def _get_collection(chroma_dir: str | None = None):
    client = chromadb.PersistentClient(path=_chroma_dir(chroma_dir))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def _row_to_document(row: dict[str, Any]) -> str:
    parts = [f"Command: {row.get('cmd') or ''}"]
    if row.get("cwd"):
        parts.append(f"CWD: {row['cwd']}")
    if row.get("git_repo"):
        parts.append(f"Repo: {row['git_repo']}")
    if row.get("shell"):
        parts.append(f"Shell: {row['shell']}")
    return "\n".join(parts)


def _row_to_metadata(row: dict[str, Any]) -> dict[str, Any]:
    # Chroma metadata values must be primitive types.
    return {
        "cmd": row.get("cmd") or "",
        "cmd_norm": row.get("cmd_norm") or "",
        "cwd": row.get("cwd") or "",
        "git_repo": row.get("git_repo") or "",
        "shell": row.get("shell") or "",
        "session_id": row.get("session_id") or "",
        "use_count": int(row.get("use_count") or 1),
        "first_ts": float(row.get("first_ts") or 0.0),
        "last_ts": float(row.get("last_ts") or 0.0),
    }


def _fetch_terminal_commands(db_path: Path | None = None) -> list[dict[str, Any]]:
    path = db_path or _capture_db_path()
    if not path.exists():
        return []
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(
                "SELECT cmd, cmd_norm, cwd, git_repo, session_id, shell, use_count, first_ts, last_ts "
                "FROM terminal_commands ORDER BY last_ts DESC"
            ).fetchall()
        except sqlite3.OperationalError as e:
            if "no such table" in str(e).lower():
                return []
            raise
    return [dict(r) for r in rows]


def index_terminal_commands(
    *,
    db_path: Path | None = None,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
    batch_size: int = 32,
) -> dict[str, int]:
    """Read terminal_commands from SQLite and upsert embeddings into ChromaDB.

    Returns counts for observability. Safe to re-run; upserts by cmd_norm.
    """
    rows = _fetch_terminal_commands(db_path)
    if not rows:
        return {"rows": 0, "indexed": 0}

    collection = _get_collection(chroma_dir)
    url = resolve_ollama_url(ollama_url)
    model = resolve_embed_model(embed_model)

    indexed = 0
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        ids = [r["cmd_norm"] for r in batch]
        docs = [_row_to_document(r) for r in batch]
        metas = [_row_to_metadata(r) for r in batch]
        embeddings = embed_texts(docs, ollama_url=url, model=model)
        collection.upsert(ids=ids, embeddings=embeddings, documents=docs, metadatas=metas)
        indexed += len(batch)
    return {"rows": len(rows), "indexed": indexed}


def _row_to_result(row: dict[str, Any], *, distance: float | None = None) -> dict[str, Any]:
    return {
        "id": row.get("cmd_norm") or row.get("id"),
        "distance": distance,
        "command": row.get("cmd"),
        "cmd_norm": row.get("cmd_norm"),
        "cwd": row.get("cwd"),
        "git_repo": row.get("git_repo") or None,
        "shell": row.get("shell"),
        "use_count": row.get("use_count"),
        "last_ts": row.get("last_ts"),
        "first_ts": row.get("first_ts"),
    }


def search_terminal_commands_recent(
    query: str,
    *,
    n: int = 6,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Structured recency/keyword lookup from SQLite (complements semantic search)."""
    if not query or not query.strip():
        return []
    path = db_path or _capture_db_path()
    if not path.exists():
        return []
    q = query.lower()
    # Extract simple intent hints; keep it cheap and local.
    wants_git = "git" in q
    wants_commit = "commit" in q
    wants_last = any(w in q for w in ("last", "latest", "recent", "most recent", "previous", "before that", "before", "earlier", "prior"))
    if not (wants_last or wants_git or wants_commit):
        return []

    clauses = ["1=1"]
    params: list[Any] = []
    if wants_git and wants_commit:
        # Actual git commit invocations (avoid matching search URLs/tooling text).
        clauses.append("lower(cmd) LIKE ?")
        params.append("%git commit%")
        clauses.append("lower(cmd) NOT LIKE ?")
        params.append("curl%/api/terminal/search%")
    else:
        if wants_git:
            clauses.append("lower(cmd) LIKE ?")
            params.append("%git%")
        if wants_commit:
            clauses.append("lower(cmd) LIKE ?")
            params.append("%commit%")
    sql = (
        "SELECT cmd, cmd_norm, cwd, git_repo, session_id, shell, use_count, first_ts, last_ts "
        f"FROM terminal_commands WHERE {' AND '.join(clauses)} ORDER BY last_ts DESC LIMIT ?"
    )
    params.append(max(1, min(n, 20)))
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(sql, params).fetchall()
        except sqlite3.OperationalError as e:
            if "no such table" in str(e).lower():
                return []
            raise
    return [_row_to_result(dict(r)) for r in rows]


def search_terminal_commands(
    query: str,
    *,
    n: int = 8,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> list[dict[str, Any]]:
    """Hybrid-ish retrieval: structured recent matches (when applicable) + semantic search."""
    if not query or not query.strip():
        return []

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1) Structured recency/keyword matches (helps "last git commit" etc.)
    try:
        for r in search_terminal_commands_recent(query, n=min(n, 6)):
            key = str(r.get("cmd_norm") or r.get("id"))
            if key and key not in seen:
                seen.add(key)
                r["match"] = "recent/keyword"
                merged.append(r)
    except Exception:
        pass

    # 2) Semantic vector search
    try:
        collection = _get_collection(chroma_dir)
        q_emb = embed_texts([query], ollama_url=resolve_ollama_url(ollama_url), model=resolve_embed_model(embed_model))[0]
        res = collection.query(
            query_embeddings=[q_emb],
            n_results=max(1, min(n, 50)),
            include=["documents", "metadatas", "distances"],
        )
        ids = (res.get("ids") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        for j, id_ in enumerate(ids):
            meta = metas[j] if j < len(metas) and metas[j] else {}
            key = str(meta.get("cmd_norm") or id_)
            if key in seen:
                continue
            seen.add(key)
            row = {
                "cmd": meta.get("cmd"),
                "cmd_norm": meta.get("cmd_norm"),
                "cwd": meta.get("cwd"),
                "git_repo": meta.get("git_repo") or None,
                "shell": meta.get("shell"),
                "use_count": meta.get("use_count"),
                "last_ts": meta.get("last_ts"),
                "first_ts": meta.get("first_ts"),
            }
            r = _row_to_result(row, distance=dists[j] if j < len(dists) else None)
            r["match"] = "semantic"
            merged.append(r)
    except Exception:
        # If semantic path fails, return whatever structured results we have.
        if not merged:
            raise

    # For "last/recent" intent, prioritize most recent among results.
    ql = query.lower()
    wants_git_commit = "git" in ql and "commit" in ql

    def _is_actual_git_commit(r: dict[str, Any]) -> bool:
        cmd = str(r.get("command") or "").lower()
        return "git commit" in cmd and "curl" not in cmd.split(":/", 1)[0]

    if any(w in ql for w in ("last", "latest", "recent", "most recent", "previous", "before", "earlier", "prior")):
        if wants_git_commit:
            merged.sort(key=lambda r: (0 if _is_actual_git_commit(r) else 1, -float(r.get("last_ts") or 0)))
        else:
            merged.sort(key=lambda r: float(r.get("last_ts") or 0), reverse=True)
    return merged[: max(1, min(n, 50))]
