"""Embedding helpers using a local Ollama server (/api/embed)."""
from __future__ import annotations

import os
from typing import Sequence

import httpx


def default_chroma_dir() -> str:
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    new_path = os.path.join(xdg, "mnemos", "chroma")
    legacy = os.path.join(xdg, "chatAgent", "chroma")
    if not os.path.exists(new_path) and os.path.exists(legacy):
        return legacy
    return new_path


def resolve_ollama_url(ollama_url: str | None = None) -> str:
    url = (ollama_url or os.environ.get("OLLAMA_URL") or "http://127.0.0.1:11434").rstrip("/")
    return url


def resolve_embed_model(model: str | None = None) -> str:
    return model or os.environ.get("OLLAMA_EMBED_MODEL") or "nomic-embed-text"


def embed_texts(
    texts: Sequence[str],
    *,
    ollama_url: str | None = None,
    model: str | None = None,
    timeout: float = 120.0,
) -> list[list[float]]:
    """Return one embedding vector per input text via Ollama's /api/embed.

    Requires an embedding-capable model to be pulled (e.g. `ollama pull nomic-embed-text`).
    """
    if not texts:
        return []
    url = resolve_ollama_url(ollama_url)
    payload = {"model": resolve_embed_model(model), "input": list(texts)}
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(f"{url}/api/embed", json=payload)
        resp.raise_for_status()
        data = resp.json()
    embeddings = data.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != len(texts):
        raise ValueError(f"Unexpected Ollama /api/embed response shape: keys={list(data.keys())}")
    return embeddings
