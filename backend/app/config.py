"""Runtime configuration loaded from environment variables / .env file.

LLM and search provider keys will be added here when real providers are
wired in. None are needed for the stub.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Service settings.

    Values come from the process environment, with backend/.env as a fallback.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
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


def get_settings() -> Settings:
    """Return a fresh Settings instance.

    A function (rather than a module-level singleton) makes it trivial to
    override settings in tests.
    """

    return Settings()
