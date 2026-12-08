"""Document ingestion: read -> redact -> chunk -> remember."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.memory import store

logger = logging.getLogger(__name__)


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception as e:  # pragma: no cover - optional dependency
        raise RuntimeError("PDF ingestion requires 'pypdf' (add it to deps)") from e
    reader = PdfReader(str(path))
    return "\n\n".join((page.extract_text() or "") for page in reader.pages)


def read_document(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    if p.suffix.lower() == ".pdf":
        return _read_pdf(p)
    return p.read_text(encoding="utf-8", errors="replace")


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


def ingest_document(
    path: str | None = None,
    *,
    text: str | None = None,
    tenant: str = "personal",
    namespace: str = "default",
    source: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    chunk_size: int = 1000,
    overlap: int = 150,
    importance: float = 0.5,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    """Chunk a document/text and store each chunk as a deduped memory."""
    if text is None:
        if not path:
            raise ValueError("either 'path' or 'text' is required")
        text = read_document(path)
        source = source or str(path)
    src = source or "document"
    chunks = chunk_text(text, chunk_size=chunk_size, overlap=overlap)

    ids: list[str] = []
    new = 0
    for i, chunk in enumerate(chunks):
        res = store.remember(
            chunk,
            tenant=tenant,
            namespace=namespace,
            tags=tags,
            source=src,
            metadata={**(metadata or {}), "chunk": i, "chunks_total": len(chunks)},
            importance=importance,
            chroma_dir=chroma_dir,
            ollama_url=ollama_url,
            embed_model=embed_model,
        )
        ids.append(res["id"])
        new += int(not res.get("deduplicated"))

    return {"source": src, "chunks": len(chunks), "new": new, "ids": ids}
