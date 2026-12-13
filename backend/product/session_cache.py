"""采集会话 / 短期缓存 / 请求去重 —— 缓存适配层（Redis 优先，内存降级）。

设计目标：
- 配置 ``REDIS_URL`` 时使用 Redis（DCS），用于「采集会话、短期缓存、请求去重」；
- 未配置或 Redis 不可用时，自动降级为进程内内存实现，**不影响**现有 SQLite 单机部署；
- 本模块不在导入期强依赖 redis 库（惰性导入），无 redis 也可正常 import。

注意：内存降级为单进程级，多 worker 不共享，仅作为"无 Redis 时不崩"的兜底。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

_DEFAULT_TTL = 300  # 秒


class InMemoryCache:
    """进程内降级实现（带 TTL）。"""

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def _alive(self, exp: float) -> bool:
        return exp == float("inf") or exp >= time.time()

    def set(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> None:
        exp = float("inf") if not ttl else time.time() + ttl
        with self._lock:
            self._store[key] = (exp, value)

    def get(self, key: str) -> str | None:
        with self._lock:
            item = self._store.get(key)
            if not item:
                return None
            exp, value = item
            if not self._alive(exp):
                self._store.pop(key, None)
                return None
            return value

    def set_if_absent(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> bool:
        exp = float("inf") if not ttl else time.time() + ttl
        with self._lock:
            item = self._store.get(key)
            if item and self._alive(item[0]):
                return False
            self._store[key] = (exp, value)
            return True

    def delete(self, key: str) -> None:
        with self._lock:
            self._store.pop(key, None)

    def backend(self) -> str:
        return "memory"


class RedisCache:
    """Redis（华为云 DCS）实现。"""

    def __init__(self, url: str) -> None:
        import redis  # 惰性导入，避免无 redis 环境导入失败

        self._client = redis.Redis.from_url(url, decode_responses=True)
        self._client.ping()

    def set(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> None:
        self._client.set(key, value, ex=ttl or None)

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def set_if_absent(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> bool:
        return bool(self._client.set(key, value, ex=ttl or None, nx=True))

    def delete(self, key: str) -> None:
        self._client.delete(key)

    def backend(self) -> str:
        return "redis"


_cache: InMemoryCache | RedisCache | None = None


def get_cache() -> InMemoryCache | RedisCache:
    """返回缓存实例：有 REDIS_URL 且可用则 Redis，否则内存降级。"""
    global _cache
    if _cache is not None:
        return _cache
    url = (os.environ.get("REDIS_URL") or "").strip()
    if url:
        try:
            _cache = RedisCache(url)
            return _cache
        except Exception:  # noqa: BLE001 - Redis 不可用一律降级，保证可用
            pass
    _cache = InMemoryCache()
    return _cache


# ---- 便捷封装：采集会话 / 短期缓存 / 请求去重 ----

def session_key(task_id: str, item_key: str) -> str:
    return f"rx:sess:{task_id}:{item_key}"


def put_capture_session(task_id: str, item_key: str, data: dict, ttl: int = 600) -> None:
    """保存采集会话状态（跨请求共享，便于断点续采/去重）。"""
    get_cache().set(session_key(task_id, item_key), json.dumps(data, ensure_ascii=False), ttl)


def get_capture_session(task_id: str, item_key: str) -> dict | None:
    raw = get_cache().get(session_key(task_id, item_key))
    return json.loads(raw) if raw else None


def cache_set(key: str, value: Any, ttl: int = _DEFAULT_TTL) -> None:
    get_cache().set(key, json.dumps(value, ensure_ascii=False), ttl)


def cache_get(key: str) -> Any:
    raw = get_cache().get(key)
    return json.loads(raw) if raw else None


def mark_request(token: str, ttl: int = 300) -> bool:
    """请求去重：首次请求返回 True，重复请求返回 False。"""
    return get_cache().set_if_absent(f"rx:dedupe:{token}", "1", ttl)
