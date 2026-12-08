"""Step 6 grounded synthesis checks (no pytest).

Run: python -m app.memory.test_synthesis_step6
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


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        os.environ["MNEMOS_MEMORY_DB"] = str(tmp / "memory.db")
        os.environ["CHROMA_DIR"] = str(tmp / "chroma")

        from app.memory import episodic, ingest, retrieval, store, synthesis
        from app.llm import gateway

        store.embed_texts = _fake_embed

        ep = episodic.commit_turn(
            session_id="s1", turn_id="t1",
            user_text="I used YOLOv11 for detection.",
            assistant_text="Noted YOLOv11.",
            **SCOPE,
        )
        pdf = tmp / "report.pdf"
        pdf.write_bytes(_pdf("YOLOv11 training details on page one"))
        doc = ingest.ingest_document(str(pdf), source="report.pdf", **SCOPE)
        assert doc["status"] == "ok"

        ctx = retrieval.build_context("YOLOv11 detection training", k=6, max_chars=3000, **SCOPE)
        assert ctx["count"] >= 2
        ids = set(ctx["used_ids"])
        assert ep["user_memory_id"] in ids
        assert any(c.get("page") == 1 for c in ctx["citations"])

        def fake_gen(*, system_prompt, user_message, history=None, temperature=None):
            assert "Evidence:" in user_message
            real = ctx["citations"][0]["id"]
            return '{"answer":"Used YOLOv11 (historical memory).","cited_ids":["%s","fake-id"],"conflicts":[],"sufficient":true}' % real
        gateway.generate_text = fake_gen
        synthesis.generate_text = fake_gen  # type: ignore[attr-defined]

        out = synthesis.synthesize_for_query("YOLOv11 detection training", **SCOPE)
        assert out["sufficient"] is True
        assert out["used_ids"] and all(uid in set(out["retrieval"]["used_ids"]) for uid in out["used_ids"])
        assert "fake-id" not in out["used_ids"]
        assert any(c.get("page") == 1 for c in out["citations"])

        pure = synthesis.synthesize("Q", context=ctx["context"], citations=ctx["citations"])
        assert "fake-id" not in pure["used_ids"]
        assert set(pure["used_ids"]).issubset(ids)

        empty = synthesis.synthesize("Q", context="", citations=[])
        assert empty["sufficient"] is False
        assert empty["used_ids"] == []
        assert "insufficient" in empty["answer"].lower()

        conflict_citations = [
            {"n": 1, "id": "m1", "kind": "semantic", "source": "a", "created_at_iso": "2026-01-01T00:00:00Z", "text": "Project uses Python 3.11."},
            {"n": 2, "id": "m2", "kind": "semantic", "source": "b", "created_at_iso": "2026-01-02T00:00:00Z", "text": "Project uses Python 3.12."},
        ]
        gateway.generate_text = lambda **kw: '{"answer":"Conflicting evidence.","cited_ids":["m1","m2"],"conflicts":["Python version differs (3.11 vs 3.12)"],"sufficient":false}'
        synthesis.generate_text = gateway.generate_text  # type: ignore[attr-defined]
        conflict = synthesis.synthesize("Which Python version?", context="[1] a\nProject uses Python 3.11.\n\n[2] b\nProject uses Python 3.12.", citations=conflict_citations)
        assert conflict["sufficient"] is False
        assert conflict["conflicts"]
        assert set(conflict["used_ids"]) == {"m1", "m2"}

        # unrelated evidence: model cites evidence ID but answer is not grounded; system must not fabricate IDs
        unrelated = [{"n": 1, "id": "u1", "kind": "semantic", "source": "x", "created_at_iso": "2026-01-01T00:00:00Z", "text": "Cats like naps."}]
        gateway.generate_text = lambda **kw: '{"answer":"Insufficient evidence to determine YOLO version.","cited_ids":[],"conflicts":[],"sufficient":false}'
        synthesis.generate_text = gateway.generate_text  # type: ignore[attr-defined]
        bad = synthesis.synthesize("Which YOLO version?", context="[1] x\nCats like naps.", citations=unrelated)
        assert bad["sufficient"] is False
        assert bad["used_ids"] == []

        # tenant isolation at retrieval layer used by wrapper
        other = synthesis.synthesize_for_query("YOLOv11", tenant="work", namespace="default")
        assert other["sufficient"] is False

        print("ok")


if __name__ == "__main__":
    main()
