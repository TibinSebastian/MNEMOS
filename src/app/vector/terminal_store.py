"""Index and semantically search `terminal_commands` (SQLite) in ChromaDB.

SQLite remains the primary/structured store; ChromaDB stores embeddings + metadata
for semantic retrieval ("based on need"). IDs are keyed by `cmd_norm` so updates
(dedup/last_used/use_count) upsert cleanly.
"""
from __future__ import annotations

import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Any

import chromadb

from app.vector.embeddings import default_chroma_dir, embed_texts, resolve_embed_model, resolve_ollama_url

COLLECTION_NAME = "terminal_commands"

# Words that signal "sort by recency", not "match these tokens".
_RECENCY_WORDS = frozenset((
    "last", "latest", "recent", "most", "previous", "before", "earlier", "prior",
))
# Function words we drop before using tokens as content filters.
_STOPWORDS = frozenset((
    "a", "an", "and", "are", "did", "do", "find", "for", "i", "in", "is", "it",
    "me", "my", "of", "on", "or", "ran", "run", "show", "that", "the", "to",
    "was", "were", "what", "you",
))
_TOKEN_RE = re.compile(r"[a-z0-9_.\-/]+")


def _parse_query(q: str) -> tuple[bool, list[str]]:
    """Return (recency_signal, content_tokens) parsed from a free-form query."""
    toks = _TOKEN_RE.findall((q or "").lower())
    recency = any(t in _RECENCY_WORDS for t in toks)
    content = [t for t in toks if t not in _RECENCY_WORDS and t not in _STOPWORDS]
    return recency, content


def _capture_db_path() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    explicit = os.environ.get("MNEMOS_DB") or os.environ.get("CHATAGENT_DB")
    if explicit:
        return Path(explicit)
    new_path = Path(xdg) / "mnemos" / "capture.db"
    legacy = Path(xdg) / "chatAgent" / "capture.db"
    if not new_path.exists() and legacy.exists():
        return legacy
    return new_path


def _chroma_dir(chroma_dir: str | None = None) -> str:
    path = chroma_dir or os.environ.get("CHROMA_DIR") or default_chroma_dir()
    Path(path).mkdir(parents=True, exist_ok=True)
    return path


@lru_cache(maxsize=4)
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
    """Token-driven lookup from SQLite (complements semantic search).

    Content tokens AND-filter against `cmd`; recency words sort by `last_ts`
    (otherwise by `use_count`). No tool-specific branches — everything is
    driven by the query itself.
    """
    recency, content = _parse_query(query)
    if not (recency or content):
        return []
    path = db_path or _capture_db_path()
    if not path.exists():
        return []

    clauses = ["1=1"]
    params: list[Any] = []
    for t in content:
        clauses.append("lower(cmd) LIKE ?")
        params.append(f"%{t}%")
    order = "last_ts DESC" if recency else "use_count DESC, last_ts DESC"
    sql = (
        "SELECT cmd, cmd_norm, cwd, git_repo, session_id, shell, use_count, first_ts, last_ts "
        f"FROM terminal_commands WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT ?"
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

    # Recency words in the query → prioritize most recent among results.
    recency, _ = _parse_query(query)
    if recency:
        merged.sort(key=lambda r: float(r.get("last_ts") or 0), reverse=True)
    return merged[: max(1, min(n, 50))]


if __name__ == "__main__":
    # Smoke check for the query parser; run: python -m app.vector.terminal_store
    assert _parse_query("") == (False, [])
    assert _parse_query("what was my last git commit") == (True, ["git", "commit"])
    assert _parse_query("show me recent docker ps") == (True, ["docker", "ps"])
    assert _parse_query("find all npm install") == (False, ["all", "npm", "install"])
    r, toks = _parse_query("LATEST  Git-Push")
    assert r is True and toks == ["git-push"], (r, toks)
    print("ok")
