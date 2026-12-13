"""独立临时环境验证：运行中 Redis 中断 → 自动降级内存（不阻断持久化）→ 恢复后重建 Redis 客户端可用。

不连接真实 DCS、不触碰线上：用内存伪造的 Redis 客户端模拟“运行中断/恢复”。
"""

from __future__ import annotations

import os

import pytest

from backend.product import session_cache as sc


class FakeClient:
    """最小 Redis 客户端模拟：可切换 down 模拟运行中断。"""

    def __init__(self):
        self.store = {}
        self.down = False

    def _maybe(self):
        if self.down:
            raise ConnectionError("simulated redis disconnect")

    def set(self, k, v, ex=None, nx=False):
        self._maybe()
        if nx and k in self.store:
            return False
        self.store[k] = v
        return True

    def get(self, k):
        self._maybe()
        return self.store.get(k)

    def delete(self, k):
        self._maybe()
        self.store.pop(k, None)
        return 1

    def ping(self):
        self._maybe()
        return True


def _build_redis_cache(fake: FakeClient) -> sc.RedisCache:
    rc = sc.RedisCache.__new__(sc.RedisCache)  # 绕开 __init__（不连真实 Redis）
    rc._client = fake
    rc._healthy = True
    rc.last_error = None
    return rc


def setup_function() -> None:
    sc._cache = None
    sc.reset_stats()
    os.environ.pop("REDIS_URL", None)


def test_runtime_disconnect_degrades_then_recovers() -> None:
    fake = FakeClient()
    rc = _build_redis_cache(fake)
    sc._cache = rc
    c = sc.get_cache()
    assert c.backend() == "redis"
    c.set("k", "v")
    assert c.get("k") == "v"

    # 运行中中断：客户端抛错 → 标记不健康
    fake.down = True
    with pytest.raises(Exception):
        c.get("k")
    assert rc.is_healthy() is False

    # 自动降级：get_cache 检测不健康 → 换内存后端，读写仍可用
    c2 = sc.get_cache()
    assert c2.backend() == "memory"
    c2.set("k", "mem")
    assert c2.get("k") == "mem"

    # 恢复：Redis 可用后重建客户端 → 重新切回 redis
    fake2 = FakeClient()
    sc._cache = _build_redis_cache(fake2)
    c3 = sc.get_cache()
    assert c3.backend() == "redis"
    c3.set("k", "redis-again")
    assert c3.get("k") == "redis-again"


def test_degrade_does_not_block_sqlite_persistence(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("REFLEXID_DATABASE_URL", "sqlite:///" + str(tmp_path / "deg.db").replace("\\", "/"))
    from backend.product import db

    db._engine = None
    db.ensure_schema()
    sc._cache = None  # 无 Redis → 内存降级
    assert sc.get_cache().backend() == "memory"
    # 缓存降级期间仍可正常持久化任务（不阻断）
    with db.conn() as con:
        now = db.now_iso()
        con.execute(db.tasks.insert().values(
            id="tDeg", template_key="k", template_name="n", device_model="", delivery_type="",
            region_rule="", status="collecting", note="", owner_id="", created_at=now, updated_at=now,
        ))
        n = con.execute(db.select(db.func.count()).select_from(db.tasks)).scalar()
    assert n >= 1
    db._engine = None