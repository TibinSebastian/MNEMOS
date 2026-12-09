"""Index terminal_commands (SQLite primary store) into ChromaDB (vector store).

Usage:
    python -m app.terminal.vector_index

Requires an embedding-capable Ollama model (OLLAMA_EMBED_MODEL, default nomic-embed-text):
    ollama pull nomic-embed-text
"""
from __future__ import annotations

import sys


def main() -> None:
    try:
        from app.vector.terminal_store import index_terminal_commands

        result = index_terminal_commands()
        print(f"terminal_commands indexed: {result}")
    except Exception as e:  # noqa: BLE001
        print(f"vector index failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
