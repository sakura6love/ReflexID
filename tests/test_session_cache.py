"""缓存适配层单测：Redis 缺失时内存降级、会话/去重/TTL 行为。

不依赖真实 Redis；验证"无 REDIS_URL 时优雅降级且功能可用"。
"""

from __future__ import annotations

import time

from backend.product import session_cache as sc


def setup_function() -> None:
    # 每个用例重置单例并确保处于无 Redis 的降级模式
    sc._cache = None
    import os

    os.environ.pop("REDIS_URL", None)


def test_fallback_backend_is_memory() -> None:
    assert sc.get_cache().backend() == "memory"


def test_capture_session_roundtrip() -> None:
    sc.put_capture_session("t1", "package_sn", {"last_sn": "PF5VLFT4"})
    got = sc.get_capture_session("t1", "package_sn")
    assert got is not None and got["last_sn"] == "PF5VLFT4"


def test_dedupe_first_true_then_false() -> None:
    assert sc.mark_request("token-abc") is True
    assert sc.mark_request("token-abc") is False


def test_cache_ttl_expiry() -> None:
    sc.cache_set("k", {"v": 1}, ttl=1)
    assert sc.cache_get("k") == {"v": 1}
    time.sleep(1.1)
    assert sc.cache_get("k") is None


def test_sqlite_remains_default_fallback() -> None:
    # 保留 SQLite 降级：默认 DATABASE_URL 仍为 sqlite
    from backend.product import db

    assert db.DEFAULT_URL.startswith("sqlite")
