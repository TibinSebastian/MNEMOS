"""Step 5 ingestion/indexing checks (no pytest).

Run: python -m app.memory.test_ingest_step5
"""
from __future__ import annotations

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


def _make_pdf(text: str | None) -> bytes:
    if text is None:
        content = b""
    else:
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
    out += b"xref\n0 6\n"
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def _pdf_with_text(text: str) -> bytes:
    return _make_pdf(text)


def _empty_pdf() -> bytes:
    return _make_pdf(None)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        os.environ["MNEMOS_MEMORY_DB"] = str(tmp / "memory.db")
        os.environ["CHROMA_DIR"] = str(tmp / "chroma")

        from app.memory import episodic, ingest, retrieval, store
        from app.memory.db import session

        store.embed_texts = _fake_embed

        # PDF ingest + provenance + retrieval
        pdf = tmp / "doc.pdf"
        pdf.write_bytes(_pdf_with_text("Hello YOLO PDF page one"))
        res = ingest.ingest_document(str(pdf), **SCOPE)
        assert res["status"] == "ok" and res["chunks"] >= 1, res
        got = store.get(res["ids"][0], **SCOPE)
        assert got["metadata"]["page"] == 1
        assert got["metadata"]["source_id"] == res["source_id"]
        hits = retrieval.recall("YOLO PDF page", k=5, touch=False, **SCOPE)
        assert any(h["id"] in res["ids"] for h in hits), hits

        # scanned/empty PDF
        bad = tmp / "empty.pdf"
        bad.write_bytes(_empty_pdf())
        try:
            ingest.ingest_document(str(bad), **SCOPE)
        except ValueError as e:
            assert "no extractable text" in str(e).lower(), e
        else:
            raise AssertionError("empty PDF should fail")

        # markdown/text ingestion
        md = tmp / "notes.md"
        md.write_text("# Title\n\nPostgreSQL 16 is used.", encoding="utf-8")
        md_res = ingest.ingest_document(str(md), source="notes.md", **SCOPE)
        assert md_res["kind"] == "markdown" and md_res["new"] >= 1
        txt_res = ingest.ingest_text("plain text memory content", source="txt:1", **SCOPE)
        assert txt_res["kind"] == "text" and txt_res["new"] >= 1

        # idempotent re-ingest
        again = ingest.ingest_document(str(md), source="notes.md", **SCOPE)
        assert again["deduplicated"] is True and again["new"] == 0, again

        # changed content handled predictably (replace old source memories)
        md.write_text("# Title\n\nPostgreSQL 17 is now used.", encoding="utf-8")
        changed = ingest.ingest_document(str(md), source="notes.md", **SCOPE)
        assert changed["status"] == "ok" and changed["replaced"] >= 1, changed
        old_hits = retrieval.recall("PostgreSQL 16", k=5, touch=False, **SCOPE)
        assert not any("16 is used" in h["text"] for h in old_hits), old_hits
        new_hits = retrieval.recall("PostgreSQL 17", k=5, touch=False, **SCOPE)
        assert any("17 is now used" in h["text"] for h in new_hits), new_hits

        # URL ingestion through unified pipeline (mock fetch)
        import app.memory.ingest as ingest_mod
        real_fetch = ingest_mod.fetch_url_text
        ingest_mod.fetch_url_text = lambda url, timeout=20.0, max_chars=50000: "Web page says MNEMOS uses SQLite and Chroma."  # type: ignore[assignment]
        url_res = ingest.ingest_document(url="https://example.com/mnemos", **SCOPE)
        assert url_res["kind"] == "web" and url_res["status"] == "ok", url_res
        url_hits = retrieval.recall("MNEMOS uses SQLite and Chroma", k=5, touch=False, **SCOPE)
        assert any(h["id"] in url_res["ids"] for h in url_hits), url_hits
        ingest_mod.fetch_url_text = real_fetch  # type: ignore[assignment]

        # enrichment routes through unified ingestion
        from app.memory import enrichment
        ingest_mod.fetch_url_text = lambda url, timeout=20.0, max_chars=50000: "A long page about memory systems."  # type: ignore[assignment]
        enrichment.generate_text = lambda **kw: "summary note"  # type: ignore[assignment]
        enr = enrichment.enrich_url("https://example.com/enrich", tenant="personal", namespace="default")
        assert enr["status"] == "ok" and enr["source_id"], enr
        ingest_mod.fetch_url_text = real_fetch  # type: ignore[assignment]

        # embedding failure leaves indexed=0 but FTS recall still works; reindex recovers
        def boom(texts, **kw):
            raise RuntimeError("embed down")
        store.embed_texts = boom
        fail_res = ingest.ingest_text("Unindexed but searchable fallback content.", source="fail:1", **SCOPE)
        assert fail_res["status"] == "ok", fail_res
        mem_id = fail_res["ids"][0]
        row = store.get(mem_id, **SCOPE)
        assert row["indexed"] is False, row
        fts_hits = retrieval.recall("Unindexed searchable fallback", k=5, touch=False, **SCOPE)
        assert any(h["id"] == mem_id for h in fts_hits), fts_hits
        store.embed_texts = _fake_embed
        rep = store.reindex(**SCOPE)
        assert rep["indexed"] >= 1, rep
        row2 = store.get(mem_id, **SCOPE)
        assert row2["indexed"] is True, row2

        # rebuild index from SQLite scoped
        other = ingest.ingest_text("other tenant memory", source="o1", tenant="work", namespace="default")
        rb = store.rebuild_index(**SCOPE)
        assert rb["scope"] == {"tenant": "personal", "namespace": "default"}
        # other tenant still present
        other_hits = retrieval.recall("other tenant memory", k=5, touch=False, tenant="work", namespace="default")
        assert any(h["id"] in other["ids"] for h in other_hits), other_hits
        # scoped isolation: personal rebuild didn't remove work chroma rows
        work_ids = store.get_collection().get(where={"$and":[{"tenant":{"$eq":"work"}},{"namespace":{"$eq":"default"}}]}).get("ids", [])
        assert any(i in work_ids for i in other["ids"]), work_ids

        # tenant/namespace isolation during ingestion
        ns_res = ingest.ingest_text("namespace isolated", source="ns1", tenant="personal", namespace="private")
        assert retrieval.recall("namespace isolated", k=5, touch=False, tenant="personal", namespace="default") == []
        assert retrieval.recall("namespace isolated", k=5, touch=False, tenant="personal", namespace="private")

        # existing episodic recall remains functional
        ep = episodic.commit_turn(session_id="s-ep", turn_id="t-ep", user_text="I used YOLOv11 before", assistant_text="ack", **SCOPE)
        ep_hits = retrieval.recall("YOLOv11 before", k=5, touch=False, **SCOPE)
        assert any(h["id"] == ep["user_memory_id"] for h in ep_hits), ep_hits

        print("ok")


if __name__ == "__main__":
    main()
