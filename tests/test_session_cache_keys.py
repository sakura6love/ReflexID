"""缓存键隔离 / TTL / 计数 / Redis 降级 专项测试（纯本地，不接云端 DCS）。"""

from __future__ import annotations

import os
import time

from backend.product import session_cache as sc


def setup_function() -> None:
    sc._cache = None
    sc.reset_stats()
    os.environ.pop("REDIS_URL", None)


def test_session_key_isolation_dimensions() -> None:
    assert sc.session_key("u1", "t1", "i1") != sc.session_key("u2", "t1", "i1")
    assert sc.session_key("u1", "t1", "i1") != sc.session_key("u1", "t2", "i1")
    assert sc.session_key("u1", "t1", "i1") != sc.session_key("u1", "t1", "i2")
    assert sc.session_key("u1", "t1", "i1") == "rx:sess:u1:t1:i1"


def test_ocr_key_isolation_dimensions() -> None:
    base = sc.ocr_key("u1", "t1", "i1", "single", "full", "v1", "m1", "h1")
    assert base == "rx:ocr:u1:t1:i1:single:full:v1:m1:h1"
    assert base != sc.ocr_key("u1", "t1", "i2", "single", "full", "v1", "m1", "h1")
    assert base != sc.ocr_key("u1", "t1", "i1", "coframe", "full", "v1", "m1", "h1")
    assert base != sc.ocr_key("u1", "t1", "i1", "single", "1_2_3_4", "v1", "m1", "h1")
    assert base != sc.ocr_key("u1", "t1", "i1", "single", "full", "v2", "m1", "h1")
    assert base != sc.ocr_key("u1", "t1", "i1", "single", "full", "v1", "m2", "h1")
    assert base != sc.ocr_key("u1", "t1", "i1", "single", "full", "v1", "m1", "h2")
    assert base != sc.ocr_key("u2", "t1", "i1", "single", "full", "v1", "m1", "h1")
    assert base != sc.ocr_key("u1", "t2", "i1", "single", "full", "v1", "m1", "h1")


def test_dedupe_key_contains_model_and_hash() -> None:
    k = sc.dedupe_key("u1", "t1", "i1", "single", "full", "v1", "m1", "h1")
    assert k == "rx:dedupe:u1:t1:i1:single:full:v1:m1:h1"


def test_memory_ttl_expiry() -> None:
    sc.cache_set("k", "v", ttl=1)
    assert sc.cache_get("k") == "v"
    time.sleep(1.1)
    assert sc.cache_get("k") is None


def test_stats_increment_and_reset() -> None:
    sc.reset_stats()
    sc.cache_set("x", 1)
    sc.cache_get("x")
    sc.cache_get("nope")
    s = sc.cache_stats()
    assert s["hits"] >= 1 and s["misses"] >= 1
    sc.reset_stats()
    s2 = sc.cache_stats()
    assert s2["hits"] == 0 and s2["misses"] == 0


def test_unreachable_redis_degrades_to_memory(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    sc._cache = None
    started = time.time()
    cache = sc.get_cache()
    assert cache.backend() == "memory"
    # 连接超时应生效（不长时间阻塞）
    assert time.time() - started < 5


def test_unhealthy_redis_instance_auto_degrades(monkeypatch) -> None:
    class _Unhealthy(sc.RedisCache):
        def __init__(self) -> None:  # 不导入 redis、不连接
            self._healthy = False
            self.last_error = "Simulated"

    monkeypatch.setattr(sc, "_cache", _Unhealthy())
    assert sc.get_cache().backend() == "memory"
