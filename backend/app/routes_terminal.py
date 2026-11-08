"""Retrieval endpoints for terminal-command semantic search (SQLite + ChromaDB).

Part of the retrieval path: the orchestration/LLM layer can query this "based on need"
to fetch relevant past commands as context.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/terminal", tags=["terminal"])


class TerminalSearchResult(BaseModel):
    id: str
    distance: float | None = None
    command: str | None = None
    cmd_norm: str | None = None
    cwd: str | None = None
    git_repo: str | None = None
    shell: str | None = None
    use_count: int | None = None
    last_ts: float | None = None


class TerminalSearchResponse(BaseModel):
    query: str
    results: list[TerminalSearchResult] = Field(default_factory=list)


@router.get("/search", response_model=TerminalSearchResponse)
def search_terminal(q: str = Query(..., min_length=1, description="Natural-language or keyword query"), n: int = Query(8, ge=1, le=50)) -> dict[str, Any]:
    try:
        from backend.app.vector.terminal_store import search_terminal_commands

        results = search_terminal_commands(q, n=n)
        return {"query": q, "results": results}
    except Exception as e:  # noqa: BLE001
        # Common cases: chromadb not installed, Chroma dir issues, Ollama/embed model unavailable.
        raise HTTPException(status_code=503, detail=f"terminal semantic search unavailable: {e}") from e
