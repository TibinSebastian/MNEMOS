"""Step 7 health/observability checks (no pytest).

Run: python -m app.infra.test_health_step7
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


class _FakeRedisClient:
    def __init__(self, ok=True, exc: Exception | None = None):
        self.ok = ok
        self.exc = exc
    def ping(self):
        if self.exc:
            raise self.exc
        return self.ok
    def close(self):
        return None


def _base_env(tmp: Path):
    os.environ["MNEMOS_MEMORY_DB"] = str(tmp / "memory.db")
    os.environ["CHROMA_DIR"] = str(tmp / "chroma")


def main() -> None:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        _base_env(tmp)
        from app.infra import health
        from app.api.routes import health_check
        import asyncio

        # All healthy (redis/ollama mocked)
        health.redis = type("R", (), {"Redis": staticmethod(lambda **kw: _FakeRedisClient(True))})
        health.httpx = type("H", (), {"Client": lambda timeout: _Ctx(_Resp())})
        report = health.health_report()
        assert report["status"] in {"healthy", "degraded"}
        assert report["services"]["sqlite"] is True
        assert report["services"]["chroma"] is True
        assert "checks" in report and isinstance(report["checks"], list)
        by = {c["name"]: c for c in report["checks"]}
        assert "latency_ms" in by["sqlite"]

        # liveness vs readiness
        live = health.health_report(mode="liveness")
        assert live["mode"] == "liveness"
        assert live["services"]["process"] is True

        # SQLite unavailable
        real_connect = health.connect
        def bad_connect(*a, **k):
            raise RuntimeError("db down")
        health.connect = bad_connect
        bad_db = health.health_report()
        assert bad_db["status"] == "unhealthy"
        assert bad_db["services"]["sqlite"] is False
        health.connect = real_connect

        # Chroma unavailable
        real_coll = health.store.get_collection
        health.store.get_collection = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("chroma down"))
        bad_chroma = health.health_report()
        assert bad_chroma["services"]["chroma"] is False
        assert bad_chroma["status"] == "unhealthy"
        health.store.get_collection = real_coll

        # Redis unavailable
        health.redis = type("R", (), {"Redis": staticmethod(lambda **kw: _FakeRedisClient(exc=RuntimeError("redis down")))})
        bad_redis = health.health_report()
        assert bad_redis["services"]["redis"] is False
        assert bad_redis["status"] in {"degraded", "unhealthy"}

        # Ollama unavailable
        class _BadClient:
            def __init__(self, timeout): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, url): raise RuntimeError("ollama down")
        health.httpx = type("H", (), {"Client": _BadClient})
        bad_ollama = health.health_report()
        assert bad_ollama["services"]["ollama"] is False

        # Multiple optional unavailable
        health.redis = type("R", (), {"Redis": staticmethod(lambda **kw: _FakeRedisClient(exc=RuntimeError("redis down")))})
        both = health.health_report()
        assert both["services"]["redis"] is False
        assert both["services"]["ollama"] is False
        assert both["status"] in {"degraded", "unhealthy"}

        # endpoint response structure + compat
        health.redis = type("R", (), {"Redis": staticmethod(lambda **kw: _FakeRedisClient(True))})
        health.httpx = type("H", (), {"Client": lambda timeout: _Ctx(_Resp())})
        resp = asyncio.run(health_check(mode="readiness"))
        assert resp.status in {"healthy", "degraded", "unhealthy"}
        assert isinstance(resp.services, dict)
        assert "api" in resp.services and "orchestration_layer" in resp.services and "data_layer" in resp.services
        assert resp.mode == "readiness"
        assert isinstance(resp.checks, list)

        # secret redaction
        class _SecretClient:
            def __init__(self, timeout): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, url): raise RuntimeError("Authorization: Bearer sk-secret")
        health.httpx = type("H", (), {"Client": _SecretClient})
        red = health.health_report()
        text = str(red)
        assert "sk-secret" not in text.lower()
        assert "bearer" not in str(red["checks"]).lower()

        # timeout handling (client constructed with timeout; our check uses it)
        seen = {}
        class _TimeoutClient:
            def __init__(self, timeout):
                seen["timeout"] = timeout
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, url):
                return _Resp()
        health.httpx = type("H", (), {"Client": _TimeoutClient})
        health.health_report(timeout_s=0.01)
        assert seen["timeout"] == 0.01

    print("ok")


class _Resp:
    def raise_for_status(self):
        return None


class _Ctx:
    def __init__(self, resp):
        self.resp = resp
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def get(self, url):
        return self.resp


if __name__ == "__main__":
    main()
