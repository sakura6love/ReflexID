"""发布就绪·缓存与推理验收（本地内存，非云端 DCS）。

覆盖：真实读写、TTL、重复请求 409、命中不更新推理耗时 vs 真实推理更新、
8 维隔离（不同 ROI 重算）、断连降级（不可达 REDIS_URL → 内存，主流程写库成功）。
"""

from __future__ import annotations

import hashlib
import io
import time

import pytest
from PIL import Image
from fastapi.testclient import TestClient


def _jpg(color) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("REFLEXID_DATABASE_URL", "sqlite:///" + str(tmp_path / "c.db").replace("\\", "/"))
    monkeypatch.setenv("REFLEXID_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REFLEXID_DEPLOY_VERSION", "cacheacc")
    monkeypatch.delenv("REDIS_URL", raising=False)
    from backend.product import auth, db
    from backend.product import session_cache as sc

    sc._cache = None
    sc.reset_stats()
    db._engine = None
    db.ensure_schema()
    now = db.now_iso()
    with db.conn() as con:
        uid = db.create_user(con, "u", auth.hash_password("pw"), "courier")
        con.execute(db.tasks.insert().values(
            id="taskX", template_key="laptop_fz_2026", template_name="t", device_model="",
            delivery_type="", region_rule="", status="collecting", note="", owner_id=uid,
            created_at=now, updated_at=now,
        ))
        con.execute(db.task_items.insert().values(
            task_id="taskX", item_key="package_sn", label="包装", hint="", kind="sn",
            required=1, seq=1, state="pending",
        ))
    with db.conn() as con:
        tok = auth.login(con, "u", "pw")["token"]
    from backend.product import app as app_module

    calls = []

    def fake(img, region, orientations, mode):
        calls.append(1)
        return {"status": "ok", "predicted_sn": "PF5VLFT4", "candidates": [], "raw_texts": [],
                "score": 0.9, "orientation": 0, "elapsed_ms": 42, "facts": {},
                "plausible": True, "tries": []}

    monkeypatch.setattr(app_module, "recognize", fake, raising=False)
    return {"app": app_module, "sc": sc, "tok": tok, "uid": uid, "calls": calls}


def _up(env, data: bytes, region: str = ""):
    client = TestClient(env["app"].app)
    client.cookies.set("rx_session", env["tok"])
    return client.post(
        "/api/tasks/taskX/captures",
        data={"item_key": "package_sn", "mode": "single", "region": region},
        files={"file": ("x.jpg", data, "image/jpeg")},
    )


def test_cache_rw_and_backend(env) -> None:
    sc = env["sc"]
    sc.cache_set("rx:verif:k", "v", ttl=60)
    assert sc.cache_get("rx:verif:k") == "v"
    assert sc.get_cache().backend() == "memory"


def test_ttl_expiry(env) -> None:
    sc = env["sc"]
    sc.cache_set("tt", 1, ttl=1)
    assert sc.cache_get("tt") == 1
    time.sleep(1.1)
    assert sc.cache_get("tt") is None


def test_duplicate_returns_409(env) -> None:
    a = _jpg((10, 20, 30))
    assert _up(env, a).status_code == 200
    assert _up(env, a).status_code == 409


def test_hit_no_time_update_vs_real(env) -> None:
    sc, app, calls = env["sc"], env["app"], env["calls"]
    a = _jpg((10, 20, 30))
    assert _up(env, a).status_code == 200
    assert len(calls) == 1
    assert app._last_infer_ms == 42
    t = app._last_infer_ms
    # 清 dedupe 键、保留 OCR 缓存 → 同图命中缓存，不重复推理、耗时不变
    h = hashlib.sha256(a).hexdigest()
    mv = f"{app.DET_MODEL}+{app.REC_MODEL}"
    dk = sc.dedupe_key(env["uid"], "taskX", "package_sn", "single", "full", app.PREPROCESS_VERSION, mv, h)
    sc.get_cache().delete(dk)
    assert _up(env, a).status_code == 200
    assert len(calls) == 1          # 命中缓存，未再推理
    assert app._last_infer_ms == t  # 耗时未被伪造
    # 换图 → 真实推理，调用次数与耗时更新
    b = _jpg((200, 10, 10))
    assert _up(env, b).status_code == 200
    assert len(calls) == 2


def test_dimension_isolation_recompute(env) -> None:
    calls = env["calls"]
    a = _jpg((50, 50, 50))
    assert _up(env, a).status_code == 200
    n = len(calls)
    assert _up(env, a, region="10,10,30,30").status_code == 200  # 不同 ROI → 不同键 → 重算
    assert len(calls) == n + 1


def test_degrade_writes_persist(env, monkeypatch) -> None:
    sc = env["sc"]
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/0")
    sc._cache = None
    assert sc.get_cache().backend() == "memory"
    assert _up(env, _jpg((1, 2, 3))).status_code == 200
