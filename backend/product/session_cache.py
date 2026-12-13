"""采集会话 / 短期缓存 / 请求去重 —— 缓存适配层（Redis 优先，内存降级）。

设计要点：
- 键按 ``user_id + task_id + 图片内容hash + 模型版本`` 隔离，避免跨用户/任务/模型串用；
- 配置 ``REDIS_URL`` 用 Redis(DCS)：带连接/读写超时与健康检查；任一操作异常即标记不健康并自动降级为内存；
- 真实 hit/miss 计数（``cache_stats``），供诊断与管理状态页展示，禁止模拟；
- 惰性导入 redis，无 redis 库/无 REDIS_URL 时也可 import 并降级内存。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any

_DEFAULT_TTL = 300  # 秒

# 全局真实命中/未命中计数（内存/Redis 共用，进程级）
_STATS = {"hits": 0, "misses": 0}
_STATS_LOCK = threading.Lock()


def _record_hit() -> None:
    with _STATS_LOCK:
        _STATS["hits"] += 1


def _record_miss() -> None:
    with _STATS_LOCK:
        _STATS["misses"] += 1


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class InMemoryCache:
    """进程内降级实现（带 TTL + 命中计数）。"""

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
                _record_miss()
                return None
            exp, value = item
            if not self._alive(exp):
                self._store.pop(key, None)
                _record_miss()
                return None
            _record_hit()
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

    def is_healthy(self) -> bool:
        return True


class RedisCache:
    """Redis（华为云 DCS）实现：带超时/健康检查，异常标记不健康供上层降级。"""

    def __init__(self, url: str) -> None:
        import redis  # 惰性导入，避免无 redis 环境导入失败

        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            protocol=2,  # 强制 RESP2，兼容 DCS Redis 5.0（避免 HELLO 3）
            socket_connect_timeout=_env_float("REDIS_CONNECT_TIMEOUT", 0.5),
            socket_timeout=_env_float("REDIS_SOCKET_TIMEOUT", 1.0),
            health_check_interval=int(_env_float("REDIS_HEALTH_CHECK_INTERVAL", 30)),
            retry_on_timeout=False,
        )
        self._client.ping()
        self._healthy = True
        self.last_error: str | None = None

    def _ok(self) -> None:
        self._healthy = True

    def _fail(self, exc: Exception):
        self._healthy = False
        self.last_error = type(exc).__name__
        raise exc

    def set(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> None:
        try:
            self._client.set(key, value, ex=ttl or None)
            self._ok()
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)

    def get(self, key: str) -> str | None:
        try:
            value = self._client.get(key)
            self._ok()
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)
        if value is None:
            _record_miss()
        else:
            _record_hit()
        return value

    def set_if_absent(self, key: str, value: str, ttl: int = _DEFAULT_TTL) -> bool:
        try:
            result = bool(self._client.set(key, value, ex=ttl or None, nx=True))
            self._ok()
            return result
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)

    def delete(self, key: str) -> None:
        try:
            self._client.delete(key)
            self._ok()
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)

    def backend(self) -> str:
        return "redis"

    def is_healthy(self) -> bool:
        return getattr(self, "_healthy", False)


_cache: InMemoryCache | RedisCache | None = None


def get_cache() -> InMemoryCache | RedisCache:
    """返回缓存实例：有 REDIS_URL 且健康则 Redis，否则（含运行期转不健康）内存降级。"""
    global _cache
    if _cache is not None:
        if isinstance(_cache, RedisCache) and not _cache.is_healthy():
            _cache = InMemoryCache()
        return _cache
    url = (os.environ.get("REDIS_URL") or "").strip()
    if url:
        try:
            _cache = RedisCache(url)
            return _cache
        except Exception:  # noqa: BLE001 - Redis 不可用一律降级，保证可用
            _cache = None
    _cache = InMemoryCache()
    return _cache


def cache_stats() -> dict:
    """真实命中/未命中统计（供诊断/状态页）。"""
    with _STATS_LOCK:
        return {"hits": _STATS["hits"], "misses": _STATS["misses"], "backend": get_cache().backend()}


def reset_stats() -> None:
    """重置计数（仅测试用）。"""
    with _STATS_LOCK:
        _STATS["hits"] = 0
        _STATS["misses"] = 0


# ---- 键规范（唯一入口，杜绝散落字符串拼接）----

def session_key(user_id: str, task_id: str, item_key: str) -> str:
    return f"rx:sess:{user_id}:{task_id}:{item_key}"


def ocr_key(user_id: str, task_id: str, item_key: str, mode: str, roi: str,
            preprocess_version: str, model_version: str, img_hash: str) -> str:
    return f"rx:ocr:{user_id}:{task_id}:{item_key}:{mode}:{roi}:{preprocess_version}:{model_version}:{img_hash}"


def dedupe_key(user_id: str, task_id: str, item_key: str, mode: str, roi: str,
               preprocess_version: str, model_version: str, img_hash: str) -> str:
    return f"rx:dedupe:{user_id}:{task_id}:{item_key}:{mode}:{roi}:{preprocess_version}:{model_version}:{img_hash}"


# ---- 采集会话 / 缓存 / 去重 便捷封装 ----

def put_capture_session(user_id: str, task_id: str, item_key: str, data: dict, ttl: int = 600) -> None:
    get_cache().set(session_key(user_id, task_id, item_key), json.dumps(data, ensure_ascii=False), ttl)


def get_capture_session(user_id: str, task_id: str, item_key: str) -> dict | None:
    raw = get_cache().get(session_key(user_id, task_id, item_key))
    return json.loads(raw) if raw else None


def cache_set(key: str, value: Any, ttl: int = _DEFAULT_TTL) -> None:
    get_cache().set(key, json.dumps(value, ensure_ascii=False), ttl)


def cache_get(key: str) -> Any:
    raw = get_cache().get(key)
    return json.loads(raw) if raw else None


def mark_request(user_id: str, token: str, ttl: int = 300) -> bool:
    """请求级去重：首次返回 True，重复返回 False；键含 user 维度避免跨用户串用。"""
    return get_cache().set_if_absent(f"rx:dedupe:req:{user_id}:{token}", "1", ttl)
