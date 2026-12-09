"""Vector store integration (ChromaDB) for semantic retrieval.

Architecture: SQLite is the primary structured store; embeddings are indexed into
ChromaDB (local/persistent). The generic memory layer lives in `app.memory`; this
package retains the terminal-history index.
"""
from __future__ import annotations

from .terminal_store import index_terminal_commands, search_terminal_commands

__all__ = ["index_terminal_commands", "search_terminal_commands"]
