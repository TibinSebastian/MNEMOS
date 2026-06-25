# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project: mrChatAgent

A personal conversational agent that lets users ask complex questions in natural language and receive concise, source-cited summaries synthesized from live web search results. See `docs/user_story.md` for the full user story and acceptance criteria.

## Tooling

- Python 3.12 (pinned via `.python-version`).
- Project metadata in `pyproject.toml` (`name = "mrchatagent"`, `requires-python = ">=3.12"`). No runtime dependencies declared yet — add them here as the project grows.
- Virtual environment at `.venv/` (gitignored). Activate with `source .venv/bin/activate`.
- Per-service `.env` files at `backend/.env` and `frontend/.env` (gitignored) hold local secrets.

## Repository Layout

```
backend/        # Python backend (not yet implemented)
frontend/       # Frontend app (not yet implemented)
docs/           # Design docs — read these before changing architecture
  user_story.md       # Product requirements + acceptance criteria
  architecture.mermaid # Target service topology
```

## Intended Architecture (from `docs/architecture.mermaid`)

```
UI ──► API Gateway ──► NLP Service ──► Dialogue Mgmt ──► Orchestration
                                                              │
                                                       ┌──────┴──────┐
                                                       ▼             ▼
                                                 Web Search Svc  Data Store
                                                       │
                                                       ▼
                                              External Web Search APIs
```

- **Orchestration Service** is the brain: formulates search queries from dialogue context, calls the Web Search Service, stores/retrieves intermediate data, and returns synthesized answers.
- **Dialogue Management Service** owns conversation state and follow-up handling (per acceptance criteria — the agent must handle follow-up questions).
- **Web Search Service** is the only component that talks to external search APIs; everything else stays behind it.

## Conventions

- Match the layout the docs imply: `backend/` for the Python service(s), `frontend/` for the client. Don't introduce a top-level `main.py` again — wire entry points under `backend/`.
- Secrets go in `.env` files only (already gitignored). Never commit API keys.
- Keep `docs/user_story.md` and `docs/architecture.mermaid` in sync when product scope or service topology changes.
