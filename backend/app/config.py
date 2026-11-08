"""Runtime configuration loaded from environment variables / .env file.

LLM and search provider keys will be added here when real providers are
wired in. None are needed for the stub.
"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ROOT_DIR = _BACKEND_DIR.parent


class Settings(BaseSettings):
    """Service settings.

    Values come from the process environment, with .env files as fallbacks.
    """

    model_config = SettingsConfigDict(
        env_file=(_BACKEND_DIR / ".env", _ROOT_DIR / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8000

    # JSON list, e.g. ["http://localhost:8000","http://127.0.0.1:8000"]
    cors_origins: list[str] = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

    ollama_url: str
    ollama_model: str
    # Embedding model served by Ollama (must support /api/embed). Pull it: `ollama pull <model>`.
    ollama_embed_model: str = "nomic-embed-text"
    # ChromaDB persistence directory; defaults to ${XDG_DATA_HOME:-~/.local/share}/chatAgent/chroma
    chroma_dir: str | None = None


def get_settings() -> Settings:
    """Return a fresh Settings instance.

    A function (rather than a module-level singleton) makes it trivial to
    override settings in tests.
    """

    return Settings()
