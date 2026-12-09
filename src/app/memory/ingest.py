"""Unified ingestion: connectors -> normalize/redact/chunk -> persist/index.

SQLite is the source of truth. Ingestion sources are tracked for idempotency.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

from app.memory import store
from app.memory.db import require_scope, session
from app.memory.redact import redact

logger = logging.getLogger(__name__)

SUPPORTED_TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rst", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".sh", ".sql", ".go",
    ".rs", ".java", ".c", ".cpp", ".h", ".hpp", ".css", ".html", ".xml", ".csv",
}


def _now() -> float:
    return time.time()


def _checksum_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", "ignore")).hexdigest()


def _checksum_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def chunk_text(text: str, chunk_size: int = 1000, overlap: int = 150) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    chunk_size = max(200, int(chunk_size))
    overlap = max(0, min(int(overlap), chunk_size - 1))

    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            window = text[start:end]
            for sep in ("\n\n", "\n", ". "):
                idx = window.rfind(sep)
                if idx > chunk_size * 0.5:
                    end = start + idx + len(sep)
                    break
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(0, end - overlap)
    return chunks


def _read_pdf(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as e:  # pragma: no cover
        raise RuntimeError("PDF ingestion requires 'pypdf' (add it to deps)") from e
    try:
        reader = PdfReader(str(path))
    except Exception as e:
        raise RuntimeError(f"failed to read PDF: {e}") from e
    pages: list[dict[str, Any]] = []
    total_pages = len(reader.pages)
    for i, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if text:
            pages.append({"page": i, "text": text, "chars": len(text)})
    meta = {"total_pages": total_pages, "extracted_pages": len(pages)}
    if not pages:
        raise ValueError(
            f"PDF has no extractable text (may be scanned or empty): {path} (pages={total_pages})"
        )
    return pages, meta


def read_pdf(path: str | Path) -> str:
    pages, _meta = _read_pdf(Path(path))
    return "\n\n".join(p["text"] for p in pages)


def read_document(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    if p.suffix.lower() == ".pdf":
        return read_pdf(p)
    return p.read_text(encoding="utf-8", errors="replace")


def _load_file(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    suffix = p.suffix.lower()
    if suffix == ".pdf":
        pages, meta = _read_pdf(p)
        return {
            "kind": "pdf",
            "uri": str(p),
            "source": str(p),
            "checksum": _checksum_bytes(p.read_bytes()),
            "parts": [{"text": pg["text"], "metadata": {"page": pg["page"], **meta}} for pg in pages],
            "metadata": meta,
        }
    text = p.read_text(encoding="utf-8", errors="replace")
    kind = "markdown" if suffix in {".md", ".markdown"} else ("code" if suffix not in {".txt", ".rst"} and suffix in SUPPORTED_TEXT_EXTENSIONS else "text")
    return {
        "kind": kind,
        "uri": str(p),
        "source": str(p),
        "checksum": _checksum_text(text),
        "parts": [{"text": text, "metadata": {"path": str(p), "extension": suffix}}],
        "metadata": {"path": str(p), "extension": suffix},
    }


def _load_text(text: str, *, source: str | None = None, kind: str = "text", uri: str | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    norm = (text or "").strip()
    if not norm:
        raise ValueError("text is empty")
    checksum = _checksum_text(norm)
    source_uri = uri or source or f"text:{checksum}"
    return {
        "kind": kind,
        "uri": source_uri,
        "source": source or source_uri,
        "checksum": checksum,
        "parts": [{"text": norm, "metadata": dict(metadata or {})}],
        "metadata": dict(metadata or {}),
    }


def fetch_url_text(url: str, *, timeout: float = 20.0, max_chars: int = 50000) -> str:
    import re
    import httpx

    script_re = re.compile(r"(?is)<(script|style)[^>]*>.*?</\1>")
    tag_re = re.compile(r"<[^>]+>")
    ws_re = re.compile(r"\s+")
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url, headers={"User-Agent": "MNEMOS/1.0"})
        resp.raise_for_status()
        html = resp.text
    html = script_re.sub(" ", html)
    text = tag_re.sub(" ", html)
    text = ws_re.sub(" ", text).strip()
    if not text:
        raise ValueError(f"URL returned no extractable text: {url}")
    return text[:max_chars]


def _load_url(url: str, *, timeout: float = 20.0, max_chars: int = 50000) -> dict[str, Any]:
    text = fetch_url_text(url, timeout=timeout, max_chars=max_chars)
    return {
        "kind": "web",
        "uri": url,
        "source": url,
        "checksum": _checksum_text(text),
        "parts": [{"text": text, "metadata": {"url": url}}],
        "metadata": {"url": url},
    }
def _source_row(conn: Any, tenant: str, namespace: str, kind: str, uri: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM ingestion_sources WHERE tenant=? AND namespace=? AND kind=? AND uri=?",
        (tenant, namespace, kind, uri),
    ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["metadata"] = json.loads(d.get("metadata") or "{}")
    except Exception:
        d["metadata"] = {}
    return d


def _upsert_source(
    conn: Any,
    *,
    tenant: str,
    namespace: str,
    kind: str,
    uri: str,
    checksum: str,
    status: str,
    metadata: dict[str, Any] | None = None,
    source_id: str | None = None,
) -> str:
    existing = _source_row(conn, tenant, namespace, kind, uri)
    now = _now()
    meta_json = json.dumps(metadata or {}, default=str)
    if existing:
        sid = existing["id"]
        conn.execute(
            "UPDATE ingestion_sources SET checksum=?, last_ingested_at=?, status=?, metadata=? WHERE id=?",
            (checksum, now, status, meta_json, sid),
        )
        return sid
    sid = source_id or str(uuid.uuid4())
    conn.execute(
        "INSERT INTO ingestion_sources(id, tenant, namespace, kind, uri, checksum, last_ingested_at, status, metadata) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, tenant, namespace, kind, uri, checksum, now, status, meta_json),
    )
    return sid


def _delete_source_memories(conn: Any, *, tenant: str, namespace: str, source_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM memories WHERE tenant=? AND namespace=? AND source_id=? AND deleted_at IS NULL",
        (tenant, namespace, source_id),
    ).fetchall()
    ids = [r["id"] for r in rows]
    if ids:
        now = _now()
        conn.execute(
            f"UPDATE memories SET deleted_at=?, indexed=0 WHERE tenant=? AND namespace=? AND source_id=? AND deleted_at IS NULL",
            (now, tenant, namespace, source_id),
        )
        for mid in ids:
            store._fts_delete(conn, mid)
    return ids


def _ingest_loaded(
    loaded: dict[str, Any],
    *,
    tenant: str,
    namespace: str,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    force: bool = False,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    kind = loaded["kind"]
    uri = loaded["uri"]
    checksum = loaded["checksum"]
    source = loaded["source"]
    base_meta = {**(loaded.get("metadata") or {}), **(metadata or {})}

    with session() as conn:
        existing = _source_row(conn, tenant, namespace, kind, uri)
        if existing and existing.get("checksum") == checksum and existing.get("status") == "ok" and not force:
            sid = existing["id"]
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM memories WHERE tenant=? AND namespace=? AND source_id=? AND deleted_at IS NULL",
                (tenant, namespace, sid),
            ).fetchone()
            count = int(row["n"] if row else 0)
            if count > 0:
                return {
                    "source": source,
                    "source_id": sid,
                    "kind": kind,
                    "uri": uri,
                    "checksum": checksum,
                    "chunks": count,
                    "new": 0,
                    "ids": [],
                    "deduplicated": True,
                    "status": "unchanged",
                }

        sid = _upsert_source(conn, tenant=tenant, namespace=namespace, kind=kind, uri=uri,
                             checksum=checksum, status="processing", metadata=base_meta,
                             source_id=(existing or {}).get("id"))
        replaced_ids: list[str] = []
        if existing and existing.get("checksum") != checksum:
            replaced_ids = _delete_source_memories(conn, tenant=tenant, namespace=namespace, source_id=sid)

    # remove replaced ids from chroma outside tx
    for mid in replaced_ids:
        try:
            store.get_collection(chroma_dir).delete(ids=[mid])
        except Exception:
            pass

    ids: list[str] = []
    new = 0
    chunk_records: list[dict[str, Any]] = []
    try:
        for part in loaded.get("parts", []):
            part_text = (part.get("text") or "").strip()
            if not part_text:
                continue
            part_meta = {**base_meta, **(part.get("metadata") or {}), "source_id": sid, "kind": kind, "uri": uri}
            chunks = chunk_text(part_text, chunk_size=chunk_size, overlap=overlap)
            total = len(chunks)
            for i, chunk in enumerate(chunks):
                rec_meta = {**part_meta, "chunk": i, "chunks_total": total}
                res = store.remember(
                    chunk,
                    tenant=tenant,
                    namespace=namespace,
                    tags=list(tags or []) + [kind],
                    source=source,
                    metadata=rec_meta,
                    importance=importance,
                    kind="semantic",
                    source_id=sid,
                    chroma_dir=chroma_dir,
                    ollama_url=ollama_url,
                    embed_model=embed_model,
                )
                ids.append(res["id"])
                new += int(not res.get("deduplicated"))
                chunk_records.append({"id": res["id"], "deduplicated": bool(res.get("deduplicated")), "indexed": bool(res.get("indexed"))})

        if not ids:
            raise ValueError(f"no extractable text found for source: {uri}")

        with session() as conn:
            _upsert_source(conn, tenant=tenant, namespace=namespace, kind=kind, uri=uri,
                           checksum=checksum, status="ok",
                           metadata={**base_meta, "memory_count": len(ids), "chunk_count": len(chunk_records), "replaced": len(replaced_ids)},
                           source_id=sid)
    except Exception as e:
        with session() as conn:
            _upsert_source(conn, tenant=tenant, namespace=namespace, kind=kind, uri=uri,
                           checksum=checksum, status="error",
                           metadata={**base_meta, "error": str(e)}, source_id=sid)
        raise

    return {
        "source": source,
        "source_id": sid,
        "kind": kind,
        "uri": uri,
        "checksum": checksum,
        "chunks": len(ids),
        "new": new,
        "ids": ids,
        "replaced": len(replaced_ids),
        "status": "ok",
    }
def ingest_text(
    text: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    source: str | None = None,
    uri: str | None = None,
    kind: str = "text",
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    force: bool = False,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    loaded = _load_text(text, source=source, kind=kind, uri=uri, metadata=metadata)
    return _ingest_loaded(loaded, tenant=tenant, namespace=namespace, tags=tags, metadata=metadata,
                          chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                          chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)


def ingest_file(
    path: str | Path,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    force: bool = False,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    loaded = _load_file(path)
    if source:
        loaded["source"] = source
    return _ingest_loaded(loaded, tenant=tenant, namespace=namespace, tags=tags, metadata=metadata,
                          chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                          chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)


def ingest_url(
    url: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    force: bool = False,
    timeout: float = 20.0,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    tenant, namespace = require_scope(tenant, namespace)
    loaded = _load_url(url, timeout=timeout)
    if source:
        loaded["source"] = source
    return _ingest_loaded(loaded, tenant=tenant, namespace=namespace, tags=tags, metadata=metadata,
                          chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                          chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)


def ingest_document(
    path: str | None = None,
    *,
    text: str | None = None,
    url: str | None = None,
    tenant: str | None = None,
    namespace: str | None = None,
    source: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    force: bool = False,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    """Unified ingestion entrypoint (file/text/url)."""
    tenant, namespace = require_scope(tenant, namespace)
    if url:
        return ingest_url(url, tenant=tenant, namespace=namespace, source=source, tags=tags, metadata=metadata,
                          chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                          chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)
    if text is not None:
        if not str(text).strip():
            raise ValueError("text is empty")
        return ingest_text(text, tenant=tenant, namespace=namespace, source=source, tags=tags, metadata=metadata,
                           chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                           chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)
    if not path:
        raise ValueError("either 'path', 'text', or 'url' is required")
    return ingest_file(path, tenant=tenant, namespace=namespace, source=source, tags=tags, metadata=metadata,
                       chunk_size=chunk_size, overlap=overlap, importance=importance, force=force,
                       chroma_dir=chroma_dir, ollama_url=ollama_url, embed_model=embed_model)
