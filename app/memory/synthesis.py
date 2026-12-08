"""Synthesis: answer a query from retrieved memories, with citations.

This is a *tool*, not an autonomous agent loop — the master agent decides when to
call it. It never invents facts: if the memories don't cover the question, it says so.
"""
from __future__ import annotations

import logging

from app.memory import retrieval
from app.llm.gateway import generate_text

logger = logging.getLogger(__name__)

SYSTEM = (
    "You are MNEMOS's synthesis layer. Answer the user's question using ONLY the "
    "provided memories. Cite each claim with the memory number in square brackets, "
    "e.g. [1]. If the memories do not contain the answer, say so explicitly and do "
    "not invent facts. Be concise."
)


def synthesize(
    query: str,
    *,
    tenant: str = "personal",
    namespace: str = "default",
    k: int = 8,
    max_chars: int = 4000,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict:
    ctx = retrieval.build_context(
        query,
        tenant=tenant,
        namespace=namespace,
        k=k,
        max_chars=max_chars,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
    )
    if not ctx["context"]:
        return {"answer": "No relevant memories found.", "citations": [], "used_ids": []}

    system_prompt = SYSTEM + "\n\n## Memories\n" + ctx["context"]
    try:
        answer = generate_text(system_prompt=system_prompt, user_message=query, history=None)
    except Exception as e:
        logger.exception("synthesis failed")
        return {
            "answer": f"(synthesis error: {e})",
            "citations": ctx["citations"],
            "used_ids": ctx["used_ids"],
            "error": True,
        }
    return {"answer": answer, "citations": ctx["citations"], "used_ids": ctx["used_ids"]}
