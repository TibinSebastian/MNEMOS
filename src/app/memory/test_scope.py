"""Scope propagation/enforcement checks (no pytest).

Run: python -m app.memory.test_scope
"""
from __future__ import annotations

import asyncio
import os
import tempfile

TENANT = "personal"
NAMESPACE = "default"


def _fake_embed(texts, *, ollama_url=None, model=None, timeout=None):
    return [[float((i + 1) % 7 == 0) for i in range(8)] for _ in texts]


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MNEMOS_MEMORY_DB"] = os.path.join(tmp, "memory.db")
        os.environ["CHROMA_DIR"] = os.path.join(tmp, "chroma")

        from app.memory import links, retrieval, store
        from app.mcp_client import retrieve_context_via_mcp
        from app.pipeline import retrieve_context

        store.embed_texts = _fake_embed

        # missing tenant fails explicitly
        for fn, args, kwargs in [
            (store.remember, ("x",), {"tenant": None, "namespace": NAMESPACE}),
            (retrieval.recall, ("x",), {"tenant": TENANT, "namespace": ""}),
            (links.neighbors, ("id",), {"tenant": " ", "namespace": NAMESPACE}),
        ]:
            try:
                fn(*args, **kwargs)
            except ValueError:
                pass
            else:
                raise AssertionError(f"missing scope not rejected: {fn.__name__}")

        # cross-tenant/namespace isolation
        a = store.remember("alpha memory", tenant="A", namespace="ns1")
        b = store.remember("alpha memory", tenant="B", namespace="ns1")
        c = store.remember("alpha memory", tenant="A", namespace="ns2")
        assert store.get(a["id"], tenant="B", namespace="ns1") is None
        assert [h["id"] for h in retrieval.recall("alpha", tenant="B", namespace="ns1", touch=False)] == [b["id"]]
        assert [h["id"] for h in retrieval.recall("alpha", tenant="A", namespace="ns2", touch=False)] == [c["id"]]

        # traversal cannot cross tenant/namespace
        a2 = store.remember("beta", tenant="A", namespace="ns1")
        links.add_link(a["id"], a2["id"], tenant="A", namespace="ns1", relation="related")
        b2 = store.remember("beta", tenant="B", namespace="ns1")
        links.add_link(b["id"], b2["id"], tenant="B", namespace="ns1", relation="related")
        assert links.neighbors(a["id"], tenant="B", namespace="ns1") == []
        assert links.traverse(a["id"], tenant="B", namespace="ns1")["nodes"] == []

        # terminal/web retrieval still works and scope survives pipeline -> mcp client
        calls = []

        async def fake_call(server_name, tool_name, arguments, *, timeout=30):
            calls.append((server_name, tool_name, arguments, timeout))
            if server_name == "terminal":
                return [{"cmd": "ls"}]
            if server_name == "websearch":
                return [{"title": "hit"}]
            return {"error": "unexpected"}

        import app.pipeline as pipeline
        import app.mcp_client as mcp_client

        mcp_client.call_mcp_tool = fake_call  # type: ignore[assignment]
        pipeline.retrieve_context_via_mcp = mcp_client.retrieve_context_via_mcp  # type: ignore[assignment]
        pipeline.infer_intent = lambda q, h=None: ("terminal_web", "test")  # type: ignore[assignment]

        ctx = asyncio.run(
            retrieve_context(
                "ls history and web",
                tenant=TENANT,
                namespace=NAMESPACE,
                session_id="s1",
                turn_id="t1",
                history=[],
            )
        )
        assert "Terminal history" in ctx
        assert "Web search" in ctx
        assert ("terminal", "search_terminal_commands") in [(c[0], c[1]) for c in calls]
        assert ("websearch", "web_search") in [(c[0], c[1]) for c in calls]
        assert all(c[3] == 30 for c in calls)

        # missing scope fails in pipeline
        try:
            asyncio.run(retrieve_context("hi", tenant=None, namespace=NAMESPACE, session_id="s1", turn_id="t1"))
        except ValueError:
            pass
        else:
            raise AssertionError("pipeline must reject missing tenant")

        print("ok")


if __name__ == "__main__":
    main()
