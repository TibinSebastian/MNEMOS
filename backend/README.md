# mrChatAgent backend

A FastAPI service that streams synthesized answers back to the frontend as
Server-Sent Events. The current implementation is a stub: it echoes the
user's question in a canned reply and returns two placeholder sources.
Real LLM and web search providers will replace the stub later.

The full product brief lives in `../docs/user_story.md`; the target
service topology is in `../docs/architecture.mermaid`.

## Status

Early development. The stub exists so the frontend can be exercised
end-to-end. The stub function in `app/stub.py` is the single swap point
for the real implementation.

## Tech Stack

- Python 3.12 (pinned via `../.python-version`)
- FastAPI + uvicorn for the HTTP server
- pydantic-settings for configuration

## Layout

```
backend/
  app/
    __init__.py
    main.py             # FastAPI app factory, CORS, /health, run()
    routes_chat.py      # POST /api/chat (SSE)
    stub.py             # stub LLM + search (replace with real providers)
    config.py           # settings via pydantic-settings
  .env.example          # template for local secrets
  .gitignore
  pyproject.toml
```

## Setup

From the repository root:

```
cd backend
uv sync
```

`uv sync` creates `.venv/` and installs the dependencies declared in
`pyproject.toml`.

To install into the existing repository-level virtual environment
(`../.venv`) instead, run from the repository root:

```
uv pip install --python .venv/bin/python -e ./backend
```

## Configuration

Copy the template and adjust if needed:

```
cp backend/.env.example backend/.env
```

`backend/.env` is gitignored. The defaults work for local development
with the frontend served from `http://localhost:8000` via
`python -m http.server`.

## Run

From the repository root:

```
uv run --project backend uvicorn backend.app.main:app --reload
```

Or, equivalently, after `uv sync` inside `backend/`:

```
cd backend
uv run uvicorn backend.app.main:app --reload
```

The server listens on `http://127.0.0.1:8000` by default.

## Wire the frontend to it

Create `frontend/config.local.js` (gitignored) so the frontend knows
where the backend lives:

```
window.APP_CONFIG = { apiBaseUrl: "http://127.0.0.1:8000" };
```

Then serve the frontend in another terminal:

```
cd frontend
python3 -m http.server 8000
```

Open `http://localhost:8000`, type a question, and the assistant's
reply should stream in token by token, followed by the placeholder
sources list.

## Smoke test

In one terminal, start the backend. In another:

```
# Health check
curl http://127.0.0.1:8000/health

# Stream a stub reply
curl -N -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"hello"}]}'
```

You should see a sequence of `data: {"type":"content",...}` lines,
then a `data: {"type":"sources",...}` line, then `data: {"type":"done"}`.

## API

`POST /api/chat`

Request:

```
{
  "messages": [
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ]
}
```

The last message must have `role: "user"`; otherwise the endpoint
returns 422.

Response: `text/event-stream` with one JSON object per `data:` line.
Event types: `content`, `sources`, `done`, `error`.

## Where the real implementation plugs in

`app/stub.py` exposes `stream_stub_reply(messages)`, an async generator
that yields the event vocabulary above. Replace its body with a real LLM
client (e.g. Anthropic Claude streaming) and a real web search client
(e.g. Brave, Tavily, SerpAPI). Keep the same event vocabulary and
async-generator signature and no other code needs to change.
