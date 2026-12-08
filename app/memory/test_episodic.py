"""Episodic memory checks (no pytest).

Run: python -m app.memory.test_episodic
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile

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


def _count_turns(db_path, tenant, namespace, turn_id):
    from app.memory.db import connect
    from pathlib import Path
    with connect(Path(db_path)) as c:
        rows = c.execute(
            "SELECT role FROM memories WHERE tenant=? AND namespace=? AND turn_id=? AND deleted_at IS NULL ORDER BY role",
            (tenant, namespace, turn_id),
        ).fetchall()
    return [r["role"] for r in rows]


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "memory.db")
        os.environ["MNEMOS_MEMORY_DB"] = db
        os.environ["CHROMA_DIR"] = os.path.join(tmp, "chroma")

        from app.memory import episodic, store
        store.embed_texts = _fake_embed

        # commit + idempotency
        r1 = episodic.commit_turn(session_id="s1", turn_id="t1", user_text="hello", assistant_text="world", **SCOPE)
        assert r1["deduplicated"] is False
        assert _count_turns(db, "personal", "default", "t1") == ["assistant", "user"]
        r2 = episodic.commit_turn(session_id="s1", turn_id="t1", user_text="hello", assistant_text="world", **SCOPE)
        assert r2["deduplicated"] is True
        assert _count_turns(db, "personal", "default", "t1") == ["assistant", "user"]
        assert r1["episode_id"] == r2["episode_id"]

        # both turns share episode
        u = store.get(r1["user_memory_id"], **SCOPE)
        a = store.get(r1["assistant_memory_id"], **SCOPE)
        assert u["episode_id"] == a["episode_id"] == r1["episode_id"]
        assert u["kind"] == "episodic" and a["kind"] == "episodic"

        # isolation
        episodic.commit_turn(session_id="s1", turn_id="t2", user_text="x", assistant_text="y", tenant="work", namespace="default")
        assert _count_turns(db, "personal", "default", "t2") == []
        assert _count_turns(db, "work", "default", "t2") == ["assistant", "user"]

        # summary idempotency (force by calling directly)
        from app.llm import gateway
        calls = {"n": 0}
        def fake_gen(*, system_prompt, user_message, history=None, temperature=None):
            calls["n"] += 1
            return "summary"
        gateway.generate_text = fake_gen  # type: ignore[assignment]
        import app.memory.episodic as epmod
        epmod.generate_text = fake_gen  # type: ignore[assignment]
        s1 = episodic.summarize_episode(episode_id=r1["episode_id"], **SCOPE)
        s2 = episodic.summarize_episode(episode_id=r1["episode_id"], **SCOPE)
        assert s1["summary_memory_id"] == s2["summary_memory_id"]
        assert s2.get("deduplicated") is True
        assert calls["n"] == 1

        # incomplete turns never summarized
        from app.memory.db import session
        from pathlib import Path
        with session(Path(db)) as conn:
            conn.execute(
                "INSERT INTO episodes(id,tenant,namespace,session_id,started_at,turn_count,metadata) VALUES ('ep-inc','personal','default','s2',1.0,1,'{}')"
            )
            conn.execute(
                "INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,role,session_id,turn_id,episode_id,created_at,updated_at,indexed,redacted,importance,source,tags,metadata) VALUES ('m-inc','personal','default','hi','h-inc','episodic','user','s2','t-inc','ep-inc',1.0,1.0,0,0,0.5,'chat','episodic','{}')"
            )
        s3 = episodic.summarize_episode(episode_id="ep-inc", **SCOPE)
        assert s3["skipped"] == "incomplete_turns"

        # deletion
        d = episodic.delete_episode(episode_id=r1["episode_id"], **SCOPE)
        assert d["found"] is True and d["deleted_memories"] >= 2
        assert store.get(r1["user_memory_id"], **SCOPE) is None
        assert store.get(r1["assistant_memory_id"], **SCOPE) is None

        # retention
        with session(Path(db)) as conn:
            conn.execute("INSERT INTO episodes(id,tenant,namespace,session_id,started_at,turn_count,metadata) VALUES ('old','personal','default','sold',1.0,1,'{}')")
            conn.execute("INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,role,session_id,turn_id,episode_id,created_at,updated_at,indexed,redacted,importance,source,tags,metadata) VALUES ('m-old-u','personal','default','u','h-old-u','episodic','user','sold','told','old',1.0,1.0,0,0,0.5,'chat','episodic','{}')")
            conn.execute("INSERT INTO memories(id,tenant,namespace,text,content_hash,kind,role,session_id,turn_id,episode_id,created_at,updated_at,indexed,redacted,importance,source,tags,metadata) VALUES ('m-old-a','personal','default','a','h-old-a','episodic','assistant','sold','told','old',1.0,1.0,0,0,0.5,'chat','episodic','{}')")
        rr = episodic.apply_episode_retention(retention_days=0, **SCOPE)
        assert rr["episodes_deleted"] >= 1
        assert store.get("m-old-u", **SCOPE) is None

        # pipeline success commits
        from app.services.chat_service import chat_service
        import app.pipeline as pipeline
        pipeline.retrieve_context_via_mcp = lambda *a, **k: asyncio.sleep(0, result="")  # type: ignore[assignment]
        pipeline.infer_intent = lambda q, h=None: ("chat", "test")  # type: ignore[assignment]
        chat_service.generate_reply = lambda **kw: "assistant-reply"  # type: ignore[assignment]
        async def ok():
            return await pipeline.run_turn(
                "user-msg", tenant="personal", namespace="default", session_id="srun", turn_id="trun", history=[]
            )
        out = asyncio.run(ok())
        assert out == "assistant-reply"
        assert _count_turns(db, "personal", "default", "trun") == ["assistant", "user"]

        # failed generation does not commit
        def boom(**kw):
            raise RuntimeError("boom")
        chat_service.generate_reply = boom  # type: ignore[assignment]
        async def bad():
            try:
                await pipeline.run_turn(
                    "user-msg2", tenant="personal", namespace="default", session_id="srun", turn_id="tfail", history=[]
                )
            except RuntimeError:
                return "err"
        assert asyncio.run(bad()) == "err"
        assert _count_turns(db, "personal", "default", "tfail") == []

        # cancelled streaming does not commit
        async def slow_stream(**kw):
            yield "part"
            await asyncio.sleep(10)
        chat_service.stream_reply = slow_stream  # type: ignore[assignment]
        async def cancel_case():
            gen = pipeline.stream_turn(
                "user-msg3", tenant="personal", namespace="default", session_id="srun", turn_id="tcancel", history=[]
            )
            aiter = gen.__aiter__()
            await aiter.__anext__()
            await aiter.aclose()
        asyncio.run(cancel_case())
        assert _count_turns(db, "personal", "default", "tcancel") == []

        print("ok")


if __name__ == "__main__":
    main()
