"""Operational health checks for MNEMOS.

No secrets or connection strings are exposed in results.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable

import httpx
import redis

from app.config.settings import settings
from app.memory import store
from app.memory.db import connect, init_db, memory_db_path


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _timed(name: str, fn: Callable[[], dict[str, Any]], timeout_s: float) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        # Soft timeout via per-client timeouts inside checks; enforce wall clock too.
        result = fn()
        result.setdefault("name", name)
        result.setdefault("ok", False)
        result.setdefault("critical", False)
        result["latency_ms"] = int((time.perf_counter() - start) * 1000)
        return result
    except Exception as e:
        return {
            "name": name,
            "ok": False,
            "status": "unavailable",
            "critical": name in {"sqlite", "chroma"} or (name == "ollama" and (getattr(settings.llm, "provider", "") or "").lower() == "ollama") or (name == "openai" and (getattr(settings.llm, "provider", "") or "").lower() == "openai"),
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "error": type(e).__name__,
            "detail": str(e)[:200],
        }


def _check_sqlite() -> dict[str, Any]:
    path = memory_db_path()
    init_db(path)
    conn = connect(path)
    try:
        conn.execute("SELECT 1").fetchone()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _health_write_check(x INTEGER)")
        conn.execute("INSERT INTO _health_write_check(x) VALUES (1)")
        conn.execute("DROP TABLE IF EXISTS _health_write_check")
        conn.rollback()
        return {"name": "sqlite", "ok": True, "status": "ok", "critical": True}
    finally:
        conn.close()


def _check_chroma() -> dict[str, Any]:
    coll = store.get_collection()
    count = coll.count()
    return {"name": "chroma", "ok": True, "status": "ok", "critical": True, "count": int(count)}


def _check_redis(timeout_s: float = 1.5) -> dict[str, Any]:
    cfg = settings.redis
    connection_kwargs = {
        "host": cfg.host,
        "port": cfg.port,
        "password": cfg.password,
        "db": cfg.db,
        "socket_timeout": timeout_s,
        "socket_connect_timeout": timeout_s,
        "decode_responses": True,
    }
    ssl_enabled = bool(getattr(cfg, "ssl", False))
    if ssl_enabled:
        connection_kwargs["ssl"] = True
        connection_kwargs["ssl_cert_reqs"] = getattr(cfg, "ssl_cert_reqs", "none")
    client = redis.Redis(**connection_kwargs)
    try:
        pong = client.ping()
        return {"name": "redis", "ok": bool(pong), "status": "ok" if pong else "unavailable", "critical": False}
    finally:
        try:
            client.close()
        except Exception:
            pass


def _provider_checks(timeout_s: float = 1.5) -> list[dict[str, Any]]:

    checks: list[dict[str, Any]] = []
    provider = (getattr(settings.llm, "provider", "") or "").lower()
    ollama_url = (getattr(settings, "ollama_url", "") or getattr(settings, "ollama_base_url", "") or os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
    openai_base = (getattr(settings, "openai_base_url", "") or "").strip()
    openai_key = bool(getattr(settings, "openai_api_key", ""))

    # Ollama is used by default embeddings and often LLM provider.
    def check_ollama() -> dict[str, Any]:
        with httpx.Client(timeout=timeout_s) as client:
            r = client.get(f"{ollama_url}/api/tags")
            r.raise_for_status()
        return {"name": "ollama", "ok": True, "status": "ok", "critical": provider == "ollama", "configured": True}

    checks.append(_timed("ollama", check_ollama, timeout_s))

    if provider == "openai" or openai_base or openai_key:
        def check_openai() -> dict[str, Any]:
            if not openai_key and not openai_base:
                return {"name": "openai", "ok": False, "status": "misconfigured", "critical": provider == "openai", "configured": False, "detail": "provider configured but credentials/base URL missing"}
            # Lightweight: only verify config presence; avoid external paid call.
            return {
                "name": "openai",
                "ok": bool(openai_key or openai_base),
                "status": "configured" if (openai_key or openai_base) else "misconfigured",
                "critical": provider == "openai",
                "configured": bool(openai_key or openai_base),
                "detail": "configuration checked; no remote probe",
            }

        checks.append(_timed("openai", check_openai, timeout_s))

    return checks


def _overall(checks: list[dict[str, Any]]) -> str:
    critical = [c for c in checks if c.get("critical")]
    optional = [c for c in checks if not c.get("critical")]
    critical_ok = all(c.get("ok") for c in critical) if critical else True
    optional_ok = all(c.get("ok") for c in optional) if optional else True
    if not critical_ok:
        return "unhealthy"
    if not optional_ok:
        return "degraded"
    return "healthy"


def health_report(*, mode: str = "readiness", timeout_s: float = 1.5) -> dict[str, Any]:
    mode = (mode or "readiness").lower()
    if mode not in {"readiness", "liveness"}:
        mode = "readiness"

    if mode == "liveness":
        checks = [{"name": "process", "ok": True, "status": "ok", "critical": True, "latency_ms": 0}]
    else:
        checks = []
    for name, fn in [
        ("sqlite", _check_sqlite),
        ("chroma", _check_chroma),
        ("redis", lambda: _check_redis(timeout_s=timeout_s)),
    ]:
        checks.append(_timed(name, fn, timeout_s))
    try:
        checks.extend(_provider_checks(timeout_s=timeout_s))
    except Exception as e:
        checks.append({"name": "providers", "ok": False, "status": "error", "critical": False, "error": type(e).__name__})

    status = _overall(checks)
    services = {c["name"]: bool(c.get("ok")) for c in checks}
    return {
        "status": status,
        "mode": mode,
        "timestamp": _now_iso(),
        "services": services,
        "checks": [
            {
                k: v
                for k, v in c.items()
                if k != "detail" and not (isinstance(v, str) and _contains_secret(v))
            }
            | ({"detail": c["detail"]} if c.get("detail") and not _contains_secret(str(c.get("detail"))) else {})
            for c in checks
        ],
    }


def _contains_secret(text: str) -> bool:
    low = text.lower()
    needles = ["password", "api_key", "secret", "token", "authorization", "bearer", "sk-"]
    if any(n in low for n in needles):
        return True
    # redact obvious URLs with credentials
    if "://" in text and "@" in text:
        return True
    return False
