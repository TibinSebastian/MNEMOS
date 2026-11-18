"""Vector store integration (ChromaDB) for semantic retrieval.

Architecture: SQLite is the primary structured store; embeddings are indexed into
ChromaDB (local/persistent). Retrieval queries Chroma and can be consumed by the
orchestration/LLM layer "based on need".
"""
from __future__ import annotations

from .terminal_store import index_terminal_commands, search_terminal_commands

__all__ = ["index_terminal_commands", "search_terminal_commands"]
