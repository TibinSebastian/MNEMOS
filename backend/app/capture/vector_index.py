"""Index terminal_commands (SQLite primary store) into ChromaDB (vector store).

Usage:
    python -m backend.app.capture.vector_index

Requires an embedding-capable Ollama model (OLLAMA_EMBED_MODEL, default nomic-embed-text):
    ollama pull nomic-embed-text

This is an ingestion step (SQLite -> embeddings -> ChromaDB). It is intentionally
separate from the low-latency shell capture hook.
"""
from __future__ import annotations

import sys


def main() -> None:
    try:
        from backend.app.vector.terminal_store import index_terminal_commands

        result = index_terminal_commands()
        print(f"terminal_commands indexed: {result}")
    except Exception as e:  # noqa: BLE001
        print(f"vector index failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
