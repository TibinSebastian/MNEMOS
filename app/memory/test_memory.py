"""End-to-end checks for the MNEMOS memory layer (P0-P5).

Run: python -m app.memory.test_memory

Self-contained: uses a temp SQLite DB + temp Chroma dir and a deterministic fake
embedder, so it needs no Ollama/network. Verifies dedup/redaction, hybrid recall,
context assembly, relationships, ingestion, lifecycle and MCP tool registration.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import os
import tempfile

DIM = 32


def _fake_embed(texts, *, ollama_url=None, model=None, timeout=None):
    out = []
    for text in texts:
        vec = [0.0] * DIM
        for tok in (text or "").lower().split():
            h = hashlib.sha256(tok.encode("utf-8", "ignore")).digest()
            vec[h[0] % DIM] += 1.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        out.append([x / norm for x in vec])
    return out


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["MNEMOS_MEMORY_DB"] = os.path.join(tmp, "memory.db")
        os.environ["CHROMA_DIR"] = os.path.join(tmp, "chroma")

        from app.memory import enrichment, ingest, lifecycle, links, retrieval, store, synthesis
        from app.memory import worker

        store.embed_texts = _fake_embed

        # 1) remember + content-hash dedup (tags merge, same id).
        a = store.remember(
            "Apple pie recipe uses cinnamon and apples", tags=["food"], importance=0.7, source="note"
        )
        assert a["indexed"] is True, a
        b = store.remember("Apple pie recipe uses cinnamon and apples", tags=["dessert"])
        assert b["id"] == a["id"] and b["deduplicated"] is True, b
        got = store.get(a["id"])
        assert set(got["tags"]) == {"food", "dessert"}, got["tags"]

        # 2) secret redaction before persistence.
        r = store.remember("connect with password=hunter2 to the db")
        assert "[REDACTED]" in r["text"] and r["redacted"] is True, r
        assert "hunter2" not in r["text"], r["text"]

        # 3) hybrid recall returns the memory with signal breakdown.
        hits = retrieval.recall("cinnamon apples", k=5, touch=True)
        assert any(h["id"] == a["id"] for h in hits), hits
        top = next(h for h in hits if h["id"] == a["id"])
        assert {"vector", "keyword", "recency", "importance"} <= set(top["signals"]), top

        # 4) context assembly carries citations/provenance.
        ctx = retrieval.build_context("cinnamon", k=3, max_chars=1000)
        assert ctx["context"] and ctx["citations"] and ctx["used_ids"], ctx
        assert ctx["citations"][0]["n"] == 1, ctx["citations"]

        # 5) tenant isolation.
        other = store.remember("Apple pie recipe uses cinnamon and apples", tenant="work")
        assert other["id"] != a["id"], other
        assert store.get(a["id"], tenant="work") is None

        # 6) update re-indexes and changes content.
        upd = store.update(a["id"], text="Apple pie needs cinnamon, apples, and butter")
        assert "butter" in upd["text"] and upd["indexed"] is True, upd

        # 7) relationship graph: link, neighbors, traverse.
        m1 = store.remember("Project Zephyr is written in Rust", tags=["project"])
        m2 = store.remember("Run cargo build to compile Zephyr", tags=["command"])
        links.add_link(m1["id"], m2["id"], relation="uses")
        nb = links.neighbors(m1["id"], direction="out")
        assert any(n["id"] == m2["id"] and n["relation"] == "uses" for n in nb), nb
        tr = links.traverse(m1["id"], depth=2)
        assert len(tr["nodes"]) >= 2 and tr["edges"], tr

        # 8) document ingestion chunks + dedupes on re-ingest.
        doc = os.path.join(tmp, "note.md")
        with open(doc, "w", encoding="utf-8") as f:
            f.write("# Notes\n\n" + ("Zephyr build steps and deployment details. " * 40))
        ing = ingest.ingest_document(doc, tags=["doc"], chunk_size=200)
        assert ing["chunks"] >= 2 and len(ing["ids"]) == ing["chunks"], ing
        again = ingest.ingest_document(doc, tags=["doc"], chunk_size=200)
        assert again["new"] == 0, again

        # 9) near-duplicate consolidation (identical bag-of-words -> same embedding).
        c1 = store.remember("alpha beta gamma delta epsilon")
        c2 = store.remember("epsilon delta gamma beta alpha")
        co = lifecycle.consolidate(threshold=0.9, limit=50)
        assert co["merged"] >= 1, co
        remaining = [x for x in (c1["id"], c2["id"]) if store.get(x) is not None]
        assert len(remaining) == 1, (remaining, c1, c2)

        # 10) synthesis cites memories (LLM stubbed).
        synthesis.generate_text = lambda system_prompt, user_message, history=None: "Answer [1]"
        syn = synthesis.synthesize("cinnamon", k=3)
        assert syn["answer"] == "Answer [1]" and syn["citations"], syn

        # 11) enrichment summarization (LLM stubbed).
        enrichment.generate_text = lambda system_prompt, user_message, history=None: "short note"
        assert enrichment.summarize("a long page of text") == "short note"

        # 12) lifecycle: soft-delete then hard purge.
        dead = store.remember("temporary note to delete")
        assert store.forget(dead["id"])["deleted"] == 1
        assert store.get(dead["id"]) is None
        pr = lifecycle.purge_deleted(older_than_days=0)
        assert pr["purged"] >= 1, pr

        # 13) decay + counts still coherent.
        counts = store.counts()
        assert counts["total"] >= 1 and counts["indexed"] <= counts["total"], counts
        dec = lifecycle.apply_decay(half_life_days=1.0, floor=0.05)
        assert dec["updated"] >= 1, dec

        # 14) worker CLI smoke.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            worker.main(["stats"])
        assert '"total"' in buf.getvalue(), buf.getvalue()

        # 15) MCP server registers the expected federating tool surface.
        from app.mcp_servers.mnemos_mcp import server as mcp_server

        names = {t.name for t in mcp_server.mcp._tool_manager.list_tools()}
        expected = {"remember", "recall", "synthesize", "ingest_document", "link_memories", "health"}
        assert expected <= names, (expected - names, sorted(names))

        print("ok")


if __name__ == "__main__":
    main()
