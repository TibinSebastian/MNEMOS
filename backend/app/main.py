"""mrChatAgent backend entry point.

Run with:

    uvicorn backend.app.main:app --reload
    # or
    mrchatagent-backend     # via the console script defined in pyproject.toml
"""

from __future__ import annotations

import logging

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .routes_chat import router as chat_router
from .routes_terminal import router as terminal_router

logger = logging.getLogger(__name__)


def create_app() -> FastAPI:
    """Build the FastAPI app.

    Kept as a factory (rather than a module-level singleton) so tests can
    build isolated instances.
    """

    settings = get_settings()

    app = FastAPI(
        title="mrChatAGent",
        version="0.4.0",
        description=(
            "Streams synthesized answers from web search results. "
            "Currently backed by a stub; real LLM and search providers "
            "will be wired in later."
        ),
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["POST", "GET", "OPTIONS"],
        allow_headers=["*"],
    )

    app.include_router(chat_router)
    app.include_router(terminal_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Liveness probe. Returns immediately; safe to call repeatedly."""

        return {"status": "ok"}

    return app


app = create_app()


def run() -> None:
    """Entry point for the `mrchatagent-backend` console script."""

    settings = get_settings()
    uvicorn.run(
        "backend.app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    run()
