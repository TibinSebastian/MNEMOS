"""Phase 1 integration/regression suite (no pytest, deterministic).

Run: python -m app.tests.test_phase1_integration
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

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


def _pdf(text: str) -> bytes:
    safe = text.replace("(", "[").replace(")", "]")
    content = f"BT\n/F1 12 Tf\n72 100 Td\n({safe}) Tj\nET\n".encode("latin-1", "ignore")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


class _FakeRedis:
    def __init__(self):
        self.store = {}
    def rpush(self, key, value):
        self.store.setdefault(key, []).append(value)
    def ltrim(self, key, start, end):
        vals = self.store.get(key, [])
        n = len(vals)
        s = start if start >= 0 else max(0, n + start)
        e = end if end >= 0 else n + end
        self.store[key] = vals[s:e+1]
    def expire(self, key, ttl): return True
    def lrange(self, key, start, end):
        vals = self.store.get(key, [])
        return vals[start:] if end == -1 else vals[start:end+1]
    def delete(self, key): self.store.pop(key, None)
    def setex(self, key, ttl, value): self.store[key] = value
    def get(self, key): return self.store.get(key)


def _install_fake_redis():
    fake = _FakeRedis()
    from app.redis_services.message_history_store import message_history_store
    from app.redis_services.conversation_store import conversation_store
    message_history_store.__class__.redis = property(lambda self: fake)
    conversation_store.__class__.redis = property(lambda self: fake)
    return fake


def main() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        os.environ["MNEMOS_MEMORY_DB"] = str(tmp / "memory.db")
        os.environ["CHROMA_DIR"] = str(tmp / "chroma")
        os.environ["MNEMOS_DB"] = str(tmp / "capture.db")

        _install_fake_redis()

        from app.memory import episodic, ingest, links, retrieval, store, synthesis
        from app.memory.db import session
        from app.llm import gateway
        import app.pipeline as pipeline
        from app.services.chat_service import chat_service
        from app.api.routes import _sse_event_stream

        store.embed_texts = _fake_embed

        # 1) terminal capture/index (deterministic, no Ollama needed for this check)
        from app.terminal import db as term_db, record as term_record
        import importlib
        term_db = importlib.reload(term_db)
        term_record = importlib.reload(term_record)
        term_db.init_db()
        os.environ.update({
            "CHATAGENT_CMD": "git status",
            "CHATAGENT_CWD": "/tmp",
            "CHATAGENT_EXIT": "0",
            "CHATAGENT_START": "1730000000.123",
            "CHATAGENT_END": "1730000000.456",
            "CHATAGENT_REPO": "",
            "CHATAGENT_SID": "term-s1",
            "CHATAGENT_SHELL": "zsh",
        })
        term_record.record_from_env()
        with term_db.connect() as c:
            row = c.execute("SELECT cmd, exit_code FROM terminal_commands WHERE cmd_norm='git status'").fetchone()
        assert row is not None and row[0] == "git status" and row[1] == 0

        # 2) episodic conversation
        ep = episodic.commit_turn(session_id="sess-a", turn_id="turn-a1", user_text="I used YOLOv11 for detection.", assistant_text="Acknowledged YOLOv11.", **SCOPE)
        assert ep["user_memory_id"] and ep["assistant_memory_id"]

        # 3) PDF ingest + provenance
        pdf = tmp / "report.pdf"
        pdf.write_bytes(_pdf("MNEMOS PDF says YOLOv11 appears on page one"))
        doc = ingest.ingest_document(str(pdf), source="report.pdf", **SCOPE)
        assert doc["status"] == "ok"
        pdf_mem = store.get(doc["ids"][0], **SCOPE)
        assert pdf_mem["metadata"]["page"] == 1

        # 4) web URL ingest
        real_fetch = ingest.fetch_url_text
        ingest.fetch_url_text = lambda url, timeout=20.0, max_chars=50000: "Web page says MNEMOS combines SQLite and Chroma."  # type: ignore[assignment]
        web = ingest.ingest_document(url="https://example.com/mnemos", **SCOPE)
        assert web["status"] == "ok"
        ingest.fetch_url_text = real_fetch  # type: ignore[assignment]

        # 5) retrieve across source types
        ctx = retrieval.build_context("YOLOv11 page one", k=8, max_chars=4000, **SCOPE)
        kinds = {c["kind"] for c in ctx["citations"]}
        assert "episodic" in kinds
        assert "semantic" in kinds
        assert any(c.get("page") == 1 for c in ctx["citations"])

        # 6) grounded synthesis with verifiable citations
        def fake_gen(*, system_prompt, user_message, history=None, temperature=None):
            assert "Evidence:" in user_message
            real = ctx["citations"][0]["id"]
            return '{"answer":"Historical evidence indicates YOLOv11.","cited_ids":["%s","fake-id"],"conflicts":[],"sufficient":true}' % real
        gateway.generate_text = fake_gen
        synthesis.generate_text = fake_gen  # type: ignore[attr-defined]
        syn = synthesis.synthesize_for_query("YOLOv11 detection page one", **SCOPE)
        assert syn["sufficient"] is True
        assert syn["used_ids"] and all(uid in set(syn["retrieval"]["used_ids"]) for uid in syn["used_ids"])
        assert "fake-id" not in syn["used_ids"]
        assert any(c.get("page") == 1 for c in syn["citations"])

        # isolation: tenant/namespace separation in memory + retrieval
        store.remember("tenant secret", tenant="work", namespace="default", source="note")
        assert retrieval.recall("tenant secret", tenant="personal", namespace="default", touch=False) == []
        assert retrieval.recall("tenant secret", tenant="work", namespace="default", touch=False)
        try:
            store.remember("x", tenant="", namespace="default")
        except ValueError:
            pass
        else:
            raise AssertionError("missing scope must fail")

        # missing scope rejected in retrieval/session
        try:
            retrieval.build_context("x", tenant=None, namespace="default")
        except ValueError:
            pass
        else:
            raise AssertionError("missing tenant must fail")

        # Chroma unavailable -> FTS fallback
        real_get_collection = store.get_collection
        store.get_collection = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("chroma down"))
        fts_only = retrieval.recall("YOLOv11 detection", k=5, touch=False, **SCOPE)
        assert any("YOLOv11" in h["text"] for h in fts_only)
        store.get_collection = real_get_collection

        # embedding failure: persisted indexed=0, later reindex
        def boom_embed(texts, **kw): raise RuntimeError("embed down")
        store.embed_texts = boom_embed
        bad = ingest.ingest_text("recover me later", source="recover", **SCOPE)
        row = store.get(bad["ids"][0], **SCOPE)
        assert row["indexed"] is False
        store.embed_texts = _fake_embed
        rep = store.reindex(**SCOPE)
        assert rep["indexed"] >= 1
        assert store.get(bad["ids"][0], **SCOPE)["indexed"] is True

        # Redis unavailable: graceful degradation (stores return False/[] not crash)
        from app.redis_services.message_history_store import MessageHistoryStore
        from app.redis_services.conversation_store import ConversationStore
        mhs = MessageHistoryStore(); mhs.__class__.redis = property(lambda self: None)
        cs = ConversationStore(); cs.__class__.redis = property(lambda self: None)
        assert mhs.add_message("s","t","n","user","hi") is False
        assert mhs.get_messages("s","t","n",10) == []
        assert cs.load_conversation("s","t","n") is None

        # MCP unavailable but local memory recall still works
        async def failing_mcp(*args, **kwargs):
            raise RuntimeError("mcp down")
        pipeline.retrieve_context_via_mcp = failing_mcp  # type: ignore[assignment]
        pipeline.infer_intent = lambda q, h=None: ("chat", "test")  # type: ignore[assignment]
        captured = {}
        def _fake_reply(**kw):
            captured["ctx"] = kw.get("extra_context")
            return "ok"
        chat_service.generate_reply = _fake_reply  # type: ignore[assignment]
        out = asyncio.run(pipeline.run_turn("YOLOv11 detection page one", tenant="personal", namespace="default", session_id="s2", turn_id="t2", history=[]))
        assert "Retrieved memories (local)" in (captured.get("ctx") or "")
        assert "MCP retrieval error" in (captured.get("ctx") or "")
        assert out == "ok"

        # Ollama unavailable -> health degraded/unhealthy for provider depending config
        from app.infra import health
        class _BadClient:
            def __init__(self, timeout): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, url): raise RuntimeError("ollama down")
        health.httpx = type("H", (), {"Client": _BadClient})
        health.redis = type("R", (), {"Redis": staticmethod(lambda **kw: type("C", (), {"ping": lambda self: True, "close": lambda self: None})())})
        hr = health.health_report()
        assert hr["services"]["ollama"] is False

        # SQLite unavailable -> unhealthy
        real_connect = health.connect
        health.connect = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down"))
        hr2 = health.health_report()
        assert hr2["status"] == "unhealthy"
        health.connect = real_connect

        # lifecycle: delete + retention + source replacement + rebuild
        ep2 = episodic.commit_turn(session_id="s-del", turn_id="t-del", user_text="bye", assistant_text="bye", **SCOPE)
        d = episodic.delete_episode(episode_id=ep2["episode_id"], **SCOPE)
        assert d["found"] is True
        assert store.get(ep2["user_memory_id"], **SCOPE) is None
        with session(Path(os.environ["MNEMOS_MEMORY_DB"])) as conn:
            conn.execute("INSERT INTO episodes(id,tenant,namespace,session_id,started_at,turn_count,metadata) VALUES ('old-ep','personal','default','sold',1.0,1,'{}')")
            conn.execute("INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,role,session_id,turn_id,episode_id,created_at,updated_at,indexed,redacted,importance,source,tags,metadata,access_count) VALUES ('old-u','personal','default','old u','h-old-u','episodic','user','sold','told','old-ep',1.0,1.0,0,0,0.5,'chat','episodic','{}',0)")
            conn.execute("INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,role,session_id,turn_id,episode_id,created_at,updated_at,indexed,redacted,importance,source,tags,metadata,access_count) VALUES ('old-a','personal','default','old a','h-old-a','episodic','assistant','sold','told','old-ep',1.0,1.0,0,0,0.5,'chat','episodic','{}',0)")
        rr = episodic.apply_episode_retention(retention_days=0, **SCOPE)
        assert rr["episodes_deleted"] >= 1
        assert store.get("old-u", **SCOPE) is None
        old = ingest.ingest_text("v1 source content", source="src1", uri="src1", **SCOPE)
        new = ingest.ingest_text("v2 source content", source="src1", uri="src1", **SCOPE)
        assert new["replaced"] >= 1
        assert not any("v1 source content" == h["text"] for h in retrieval.recall("v1 source content", k=5, touch=False, **SCOPE))
        rb = store.rebuild_index(**SCOPE)
        assert rb["scope"]["tenant"] == "personal"

        # API/streaming/cancellation/session isolation/health endpoint
        from app.main import app
        import app.api.routes as routes_mod
        # stub pipeline & history
        async def fake_stream(*a, **k):
            yield "hello"
            yield " world"
        pipeline.stream_turn = fake_stream  # type: ignore[assignment]
        routes_mod.stream_turn = fake_stream  # type: ignore[assignment]
        client = TestClient(app)
        r = client.get("/api/v1/chatbot/?mode=readiness")
        assert r.status_code == 200
        body = r.json()
        assert "status" in body and "services" in body and "checks" in body and "mode" in body

        # streaming completion
        resp = client.post("/api/v1/chatbot/chat", json={"message": "hi", "session_id": "sess-api"}, headers={"X-Tenant":"personal","X-Namespace":"default"})
        assert resp.status_code == 200
        text = resp.text
        assert '"type": "session"' in text
        assert '"type": "content"' in text
        assert '"type": "done"' in text

        # cancellation does not commit (direct async generator)
        async def slow_stream(*a, **k):
            yield "part"
            await asyncio.sleep(10)
        pipeline.stream_turn = slow_stream  # type: ignore[assignment]
        routes_mod.stream_turn = slow_stream  # type: ignore[assignment]
        async def cancel_case():
            gen = _sse_event_stream("sess-c", "personal", "default", "turn-cancel", "cancel me")
            aiter = gen.__aiter__()
            await aiter.__anext__()  # session
            await aiter.__anext__()  # content
            await aiter.aclose()
        asyncio.run(cancel_case())
        # no episodic commit for turn-cancel
        with session(Path(os.environ["MNEMOS_MEMORY_DB"])) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM memories WHERE turn_id='turn-cancel'").fetchone()
            assert int(row["n"]) == 0

        # session isolation across tenant/namespace in manager
        from app.services.session_service import SessionManager
        sm = SessionManager()
        asyncio.run(sm.create_session(session_id="same", tenant="t1", namespace="default"))
        asyncio.run(sm.create_session(session_id="same", tenant="t2", namespace="default"))
        s1 = asyncio.run(sm.get_session("same", tenant="t1", namespace="default"))
        s2 = asyncio.run(sm.get_session("same", tenant="t2", namespace="default"))
        assert s1 is not s2

    print("ok")


if __name__ == "__main__":
    main()
