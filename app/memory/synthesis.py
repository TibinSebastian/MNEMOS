"""Grounded synthesis over already-retrieved evidence.

Synthesis is independent from retrieval. The pure `synthesize()` function accepts
assembled context/citations and never retrieves additional information.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.llm.gateway import generate_text
from app.memory.db import require_scope

logger = logging.getLogger(__name__)

SYSTEM = """You are MNEMOS's synthesis layer.
Use ONLY the provided evidence. Do not use outside knowledge.
Treat evidence as historical records, not unquestionable truth.
Distinguish historical information from current information.
If evidence is missing, weak, unrelated, or conflicting, say so clearly.
Do not fabricate facts, memory IDs, sources, or page numbers.
For factual claims derived from evidence, cite memory IDs from the evidence list.
Return ONLY valid JSON with keys:
{"answer": string, "cited_ids": [string], "conflicts": [string], "sufficient": boolean}
- cited_ids must contain only IDs present in evidence.
- conflicts should describe concrete contradictions when present, else [].
- sufficient is false when evidence is missing or too weak/conflicting to answer confidently."""


def _evidence_block(citations: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for c in citations:
        line = (
            f"[{c.get('n')}] id={c.get('id')} kind={c.get('kind') or 'semantic'} "
            f"source={c.get('source') or 'memory'} created_at={c.get('created_at_iso') or c.get('created_at') or 'unknown'}"
        )
        page = None
        meta = c.get("metadata") or {}
        if isinstance(meta, dict):
            page = meta.get("page")
        if page is None:
            page = c.get("page")
        if page is not None:
            line += f" page={page}"
        lines.append(line)
        lines.append(str(c.get("text") or c.get("excerpt") or ""))
    return "\n".join(lines).strip()


def _parse_json_object(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _normalize_conflicts(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out = []
    for v in value:
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    return out


def synthesize(query: str, *, context: str, citations: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure synthesis over already-assembled evidence. No retrieval."""
    evidence = [c for c in (citations or []) if isinstance(c, dict) and c.get("id")]
    if not (context or "").strip() or not evidence:
        return {
            "answer": "Insufficient evidence in retrieved memories to answer confidently.",
            "citations": evidence,
            "used_ids": [],
            "sufficient": False,
            "conflicts": [],
        }

    allowed = {str(c["id"]) for c in evidence}
    by_id = {str(c["id"]): c for c in evidence}
    prompt = (
        f"Question:\n{query}\n\n"
        f"Evidence:\n{_evidence_block(evidence)}\n\n"
        "Return JSON only."
    )
    try:
        raw = generate_text(system_prompt=SYSTEM, user_message=prompt, history=None)
    except Exception as e:
        logger.exception("synthesis failed")
        return {
            "answer": f"(synthesis error: {e})",
            "citations": evidence,
            "used_ids": [],
            "sufficient": False,
            "conflicts": [],
            "error": True,
        }

    obj = _parse_json_object(raw) or {}
    answer = str(obj.get("answer") or "").strip()
    cited_ids_raw = obj.get("cited_ids") if isinstance(obj.get("cited_ids"), list) else []
    cited_ids: list[str] = []
    seen: set[str] = set()
    for cid in cited_ids_raw:
        if not isinstance(cid, str):
            continue
        cid = cid.strip()
        if cid in allowed and cid not in seen:
            seen.add(cid)
            cited_ids.append(cid)
    # reject hallucinated citations by ignoring them; also fallback to bracket refs in text
    if not cited_ids:
        for m in re.findall(r"id=([A-Za-z0-9._:-]+)", answer):
            if m in allowed and m not in seen:
                seen.add(m)
                cited_ids.append(m)
        if not cited_ids:
            for n in re.findall(r"\[(\d+)\]", answer):
                try:
                    idx = int(n) - 1
                except Exception:
                    continue
                if 0 <= idx < len(evidence):
                    cid = str(evidence[idx]["id"])
                    if cid not in seen:
                        seen.add(cid)
                        cited_ids.append(cid)

    conflicts = _normalize_conflicts(obj.get("conflicts"))
    sufficient = bool(obj.get("sufficient")) if isinstance(obj.get("sufficient"), bool) else bool(cited_ids)
    if not answer:
        answer = "Insufficient evidence in retrieved memories to answer confidently."
        sufficient = False
        cited_ids = []
    if not cited_ids:
        # no valid citations => cannot make grounded factual claim
        if sufficient:
            sufficient = False
        if "insufficient" not in answer.lower():
            answer = answer.rstrip() + "\n\nInsufficient grounded citations were available for this answer."

    used = [by_id[cid] for cid in cited_ids if cid in by_id]
    return {
        "answer": answer,
        "citations": evidence,
        "used_ids": cited_ids,
        "used_citations": used,
        "sufficient": sufficient,
        "conflicts": conflicts,
    }


def synthesize_for_query(
    query: str,
    *,
    tenant: str | None = None,
    namespace: str | None = None,
    k: int = 8,
    max_chars: int = 4000,
    chroma_dir: str | None = None,
    ollama_url: str | None = None,
    embed_model: str | None = None,
) -> dict[str, Any]:
    """Convenience wrapper: retrieve then synthesize (kept separate internally)."""
    from app.memory import retrieval

    tenant, namespace = require_scope(tenant, namespace)
    ctx = retrieval.build_context(
        query,
        tenant=tenant,
        namespace=namespace,
        k=min(max(int(k), 1), 50),
        max_chars=max_chars,
        chroma_dir=chroma_dir,
        ollama_url=ollama_url,
        embed_model=embed_model,
    )
    citations = list(ctx.get("citations") or [])
    # attach text/page for synthesis evidence block
    items_by_id = {i.get("id"): i for i in ctx.get("items") or [] if i.get("id")}
    enriched = []
    for c in citations:
        item = items_by_id.get(c.get("id"), {})
        meta = item.get("metadata") or c.get("metadata") or {}
        enriched.append({**c, "text": item.get("text"), "metadata": meta, "page": c.get("page", item.get("page"))})
    result = synthesize(query, context=ctx.get("context") or "", citations=enriched)
    result["retrieval"] = {"count": ctx.get("count", 0), "used_ids": ctx.get("used_ids", [])}
    return result
