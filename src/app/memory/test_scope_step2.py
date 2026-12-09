"""Regression checks for Step 2 scope fixes (no pytest).

Run: python -m app.memory.test_scope_step2
"""
from __future__ import annotations

import asyncio

from app.config.settings import settings
from app.redis_services.message_history_store import MessageHistoryStore


class _FakeRedis:
    def __init__(self):
        self.store = {}

    def rpush(self, key, value):
        self.store.setdefault(key, []).append(value)

    def ltrim(self, key, start, end):
        vals = self.store.get(key, [])
        # Redis ltrim supports negative indices
        n = len(vals)
        s = start if start >= 0 else max(0, n + start)
        e = end if end >= 0 else n + end
        self.store[key] = vals[s : e + 1]

    def expire(self, key, ttl):
        return True

    def lrange(self, key, start, end):
        vals = self.store.get(key, [])
        if end == -1:
            return vals[start:]
        return vals[start : end + 1]

    def delete(self, key):
        self.store.pop(key, None)


async def _main() -> None:
    from app.services.session_service import SessionManager
    from app.memory.db import require_scope

    # key structure
    store = MessageHistoryStore()
    fake = _FakeRedis()
    store.__dict__["_redis"] = None
    # monkeypatch property by setting instance attr used in property? property reads redis_client; easier stub.
    store._generate_key  # ensure exists
    assert store._generate_key("t1", "ns1", "s1") == "history:t1:ns1:s1"
    assert store._generate_key("t1", "ns2", "s1") == "history:t1:ns2:s1"

    # Redis history isolation across namespaces (stubbed redis)
    store2 = MessageHistoryStore()

    class _Stub:
        redis = fake
    store2.__class__.redis = property(lambda self: fake)  # type: ignore[assignment]
    ok1 = store2.add_message("s1", "t1", "ns1", "user", "hello-ns1")
    ok2 = store2.add_message("s1", "t1", "ns2", "user", "hello-ns2")
    assert ok1 and ok2
    ns1 = store2.get_messages("s1", "t1", "ns1", 10)
    ns2 = store2.get_messages("s1", "t1", "ns2", 10)
    assert [m["text"] for m in ns1] == ["hello-ns1"]
    assert [m["text"] for m in ns2] == ["hello-ns2"]
    store2.clear_messages("s1", "t1", "ns1")
    assert store2.get_messages("s1", "t1", "ns1", 10) == []
    assert [m["text"] for m in store2.get_messages("s1", "t1", "ns2", 10)] == ["hello-ns2"]

    # session manager scope isolation
    mgr = SessionManager()
    sid = "same-session"
    s1, _ = await mgr.create_session(session_id=sid, tenant="t1", namespace="default")
    s2, _ = await mgr.create_session(session_id=sid, tenant="t2", namespace="default")
    s3, _ = await mgr.create_session(session_id=sid, tenant="t1", namespace="other")
    assert s1 == s2 == s3 == sid

    got_t1 = await mgr.get_session(sid, tenant="t1", namespace="default")
    got_t2 = await mgr.get_session(sid, tenant="t2", namespace="default")
    got_other = await mgr.get_session(sid, tenant="t1", namespace="other")
    assert got_t1 is not None and got_t1.tenant == "t1" and got_t1.namespace == "default"
    assert got_t2 is not None and got_t2.tenant == "t2" and got_t2.namespace == "default"
    assert got_other is not None and got_other.tenant == "t1" and got_other.namespace == "other"
    assert got_t1 is not got_t2
    assert got_t1 is not got_other

    # same id different tenant/namespace does not collide in cache
    assert len(mgr.sessions) == 3
    assert ("t1", "default", sid) in mgr.sessions
    assert ("t2", "default", sid) in mgr.sessions
    assert ("t1", "other", sid) in mgr.sessions

    # scope validation / missing tenant
    try:
        await mgr.get_session(sid, tenant="", namespace="default")
    except ValueError:
        pass
    else:
        raise AssertionError("missing tenant must fail")

    try:
        await mgr.get_session(sid, tenant="t1", namespace="")
    except ValueError:
        pass
    else:
        raise AssertionError("missing namespace must fail")

    # unauthorized/mismatched namespace access: different scope cannot read/delete another scope
    assert await mgr.get_session(sid, tenant="t2", namespace="other") is None
    assert await mgr.get_session(sid, tenant="t1", namespace="unauthorized") is None
    deleted = await mgr.delete_session(sid, tenant="t1", namespace="unauthorized")
    assert deleted is False
    deleted = await mgr.delete_session(sid, tenant="t2", namespace="default")
    assert deleted is True
    assert await mgr.get_session(sid, tenant="t2", namespace="default") is None
    assert await mgr.get_session(sid, tenant="t1", namespace="default") is not None
    assert await mgr.get_session(sid, tenant="t1", namespace="other") is not None

    # conversation key structure
    from app.redis_services.conversation_store import ConversationStore
    cs = ConversationStore()
    assert cs._generate_key("s1", "t1", "ns1") == "session:t1:ns1:s1"

    print("ok")


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
