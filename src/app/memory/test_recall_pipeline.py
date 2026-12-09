"""Step 4: in-process recall integration checks (no pytest).

Run: python -m app.memory.test_recall_pipeline
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path

DIM = 16
SCOPE = dict(tenant="personal", namespace="default")


def _fake_embed(texts, *, ollama_url=None, model=None, timeout=None):
    out = []
    for text in texts:
        v = [0.0] * DIM
        for tok in (text or "").lower().split():
            h = hashlib.sha256(tok.encode()).digest()
            v[h[0] % DIM] += 1.0
        n = sum(x * x for x in v) ** 0.5 or 1.0
        out.append([x / n for x in v])
    return out


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "memory.db"
        os.environ["MNEMOS_MEMORY_DB"] = str(db)
        os.environ["CHROMA_DIR"] = str(Path(tmp) / "chroma")

        from app.memory import episodic, retrieval, store
        import app.pipeline as pipeline
        from app.services.chat_service import chat_service

        store.embed_texts = _fake_embed

        # Store a YOLOv11 conversation (episodic).
        res = episodic.commit_turn(
            session_id="sess-old",
            turn_id="turn-old",
            user_text="I used YOLOv11 for object detection in this project.",
            assistant_text="Got it, you used YOLOv11 for object detection.",
            **SCOPE,
        )

        # Simulate later session/query.
        ctx = retrieval.build_context(
            "which YOLO version did I use?",
            k=5,
            max_chars=2000,
            kinds=("episodic", "semantic", "procedural"),
            exclude_turn_id="turn-new",
            **SCOPE,
        )
        assert ctx["count"] >= 1
        assert "YOLOv11" in ctx["context"]
        assert any(c["id"] == res["user_memory_id"] for c in ctx["citations"])
        assert all(c["id"] for c in ctx["citations"])
        assert all(c["kind"] == "episodic" for c in ctx["citations"])
        assert "id=" in ctx["context"] and "kind=episodic" in ctx["context"]

        # Current turn excluded.
        ctx_ex = retrieval.build_context(
            "YOLOv11 object detection",
            k=5,
            max_chars=2000,
            exclude_turn_id="turn-old",
            **SCOPE,
        )
        assert all(c["turn_id"] != "turn-old" for c in ctx_ex["citations"])

        # Tenant/namespace isolation.
        ctx_other_tenant = retrieval.build_context(
            "which YOLO version did I use?", k=5, tenant="work", namespace="default"
        )
        ctx_other_ns = retrieval.build_context(
            "which YOLO version did I use?", k=5, tenant="personal", namespace="other"
        )
        assert ctx_other_tenant["count"] == 0
        assert ctx_other_ns["count"] == 0

        # Semantic and procedural retrieval still work.
        sem = store.remember("Project uses PostgreSQL 16.", kind_is_semantic_marker=True, **SCOPE) if False else None
        store.remember("Project uses PostgreSQL 16.", source="note", tags=["db"], **SCOPE)
        proc_id = "proc-1"
        from app.memory.db import session
        with session(db) as conn:
            conn.execute(
                "INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,created_at,updated_at,indexed,redacted,importance,source,tags,metadata,access_count) "
                "VALUES ('proc-1','personal','default','To deploy run make deploy','h-proc','procedural',1.0,1.0,1,0,0.5,'runbook','deploy','{}',0)"
            )
            conn.execute("INSERT INTO memories_fts(memory_id,text,tags) VALUES ('proc-1','To deploy run make deploy','deploy')")
        # index procedural row
        store._sync_index("proc-1", "To deploy run make deploy", {"tenant":"personal","namespace":"default","source":"runbook","tags":["deploy"],"importance":0.5,"created_at":1.0,"updated_at":1.0,"embedding_model":"","content_hash":"h-proc"}, chroma_dir=None, ollama_url=None, model=store.resolve_embed_model(None))

        sem_ctx = retrieval.build_context("PostgreSQL version", k=5, kinds=("semantic",), **SCOPE)
        proc_ctx = retrieval.build_context("how to deploy", k=5, kinds=("procedural",), **SCOPE)
        assert sem_ctx["count"] >= 1 and all(c["kind"] == "semantic" for c in sem_ctx["citations"])
        assert proc_ctx["count"] >= 1 and any(c["id"] == "proc-1" for c in proc_ctx["citations"])

        # Deleted memories are not recalled.
        doomed = store.remember("Temporary YOLOv8 note", source="note", **SCOPE)
        assert any(c["id"] == doomed["id"] for c in retrieval.build_context("YOLOv8 note", k=5, **SCOPE)["citations"])
        store.forget(doomed["id"], **SCOPE)
        assert all(c["id"] != doomed["id"] for c in retrieval.build_context("YOLOv8 note", k=5, **SCOPE)["citations"])

        # Empty retrieval does not fabricate context.
        empty = retrieval.build_context("quantum gardening on mars", k=5, **SCOPE)
        assert empty["context"] == ""
        assert empty["citations"] == []
        assert empty["used_ids"] == []

        # Local recall works with MCP unavailable.
        async def failing_mcp(*args, **kwargs):
            raise RuntimeError("mcp down")
        pipeline.retrieve_context_via_mcp = failing_mcp  # type: ignore[assignment]
        pipeline.infer_intent = lambda q, h=None: ("chat", "test")  # type: ignore[assignment]
        captured = {}
        def _fake_reply(**kw):
            captured["ctx"] = kw.get("extra_context")
            return "answer [1]"
        chat_service.generate_reply = _fake_reply  # type: ignore[assignment]

        out = asyncio.run(
            pipeline.run_turn(
                "which YOLO version did I use?",
                tenant="personal",
                namespace="default",
                session_id="sess-new",
                turn_id="turn-new",
                history=[],
            )
        )
        assert "YOLOv11" in (captured.get("ctx") or "")
        assert "Retrieved memories (local)" in (captured.get("ctx") or "")
        assert "MCP retrieval error" in (captured.get("ctx") or "") or "mcp down" in (captured.get("ctx") or "")
        assert out == "answer [1]"

        print("ok")


if __name__ == "__main__":
    main()
