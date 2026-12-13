"""缓存适配层单测：Redis 缺失时内存降级、会话/去重/TTL、真实命中计数。"""

from __future__ import annotations

import os
import time

from backend.product import session_cache as sc


def setup_function() -> None:
    sc._cache = None
    sc.reset_stats()
    os.environ.pop("REDIS_URL", None)


def test_fallback_backend_is_memory() -> None:
    assert sc.get_cache().backend() == "memory"


def test_capture_session_roundtrip() -> None:
    sc.put_capture_session("u1", "t1", "package_sn", {"last_sn": "PF5VLFT4"})
    got = sc.get_capture_session("u1", "t1", "package_sn")
    assert got is not None and got["last_sn"] == "PF5VLFT4"


def test_dedupe_first_true_then_false() -> None:
    assert sc.mark_request("u1", "token-abc") is True
    assert sc.mark_request("u1", "token-abc") is False
    # 不同用户不串用
    assert sc.mark_request("u2", "token-abc") is True


def test_cache_ttl_expiry() -> None:
    sc.cache_set("k", {"v": 1}, ttl=1)
    assert sc.cache_get("k") == {"v": 1}
    time.sleep(1.1)
    assert sc.cache_get("k") is None


def test_stats_count_hits_and_misses() -> None:
    sc.reset_stats()
    sc.cache_set("a", 1)
    assert sc.cache_get("a") == 1  # hit
    assert sc.cache_get("missing") is None  # miss
    stats = sc.cache_stats()
    assert stats["hits"] >= 1
    assert stats["misses"] >= 1
    assert stats["backend"] == "memory"


def test_sqlite_remains_default_fallback() -> None:
    from backend.product import db

    assert db.DEFAULT_URL.startswith("sqlite")
