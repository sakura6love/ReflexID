"""第六阶段新功能测试：CSRF、登录失败限流、人工复核与报告字段、OCR 让路/health。

说明：`tests/conftest.py` 默认设置 REFLEXID_CSRF_DISABLE=1；CSRF 用例内多次删除该变量以启用强制校验。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image
from fastapi.testclient import TestClient


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (30, 40, 50)).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("REFLEXID_DATABASE_URL", "sqlite:///" + str(tmp_path / "s6.db").replace("\\", "/"))
    monkeypatch.setenv("REFLEXID_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REFLEXID_DEPLOY_VERSION", "s6")
    monkeypatch.delenv("REDIS_URL", raising=False)
    from backend.product import auth, db
    from backend.product import session_cache as sc
    from backend.product import app as app_module

    sc._cache = None
    db._engine = None
    db.ensure_schema()
    now = db.now_iso()
    with db.conn() as con:
        uid = db.create_user(con, "u", auth.hash_password("pw"), "courier")
        con.execute(db.tasks.insert().values(
            id="tS6", template_key="laptop_fz_2026", template_name="t", device_model="",
            delivery_type="", region_rule="", status="collecting", note="", owner_id=uid,
            created_at=now, updated_at=now,
        ))
        con.execute(db.task_items.insert().values(
            task_id="tS6", item_key="package_sn", label="包装", hint="", kind="sn",
            required=1, seq=1, state="ok",
        ))
        con.execute(db.captures.insert().values(
            id="capS6", task_id="tS6", item_key="package_sn", mode="single",
            image_path=str(tmp_path / "x.jpg"), thumb_path=str(tmp_path / "x.jpg"),
            width=64, height=48, quality="{}", created_at=now,
        ))
        con.execute(db.results.insert().values(
            capture_id="capS6", task_id="tS6", item_key="package_sn", predicted_sn="PF5VLFT4",
            candidates="[]", raw_texts="[]", status="ok", score="0.9", orientation=0,
            elapsed_ms=1, engine="test", created_at=now,
        ))
    auth._LOGIN_FAILS.clear()
    return {"app": app_module, "auth": auth, "db": db, "uid": uid}


def _login_client(env, username="u", password="pw"):
    client = TestClient(env["app"].app)
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    return client, resp


def test_csrf_enforced_when_enabled(env, monkeypatch) -> None:
    monkeypatch.delenv("REFLEXID_CSRF_DISABLE", raising=False)
    client, resp = _login_client(env)
    assert resp.status_code == 200
    csrf = client.cookies.get("rx_csrf")
    assert csrf
    # 缺 CSRF 头 → 403
    r1 = client.post("/api/tasks", json={"template_key": "laptop_fz_2026"})
    assert r1.status_code == 403
    # 带头 → 200
    r2 = client.post("/api/tasks", json={"template_key": "laptop_fz_2026"}, headers={"X-CSRF-Token": csrf})
    assert r2.status_code == 200


def test_login_rate_limit(env, monkeypatch) -> None:
    monkeypatch.setenv("REFLEXID_LOGIN_MAX_FAIL", "3")
    monkeypatch.setenv("REFLEXID_LOGIN_LOCK_SECONDS", "60")
    env["auth"]._LOGIN_FAILS.clear()
    client = TestClient(env["app"].app)
    for _ in range(3):
        assert client.post("/api/auth/login", json={"username": "u", "password": "bad"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "u", "password": "bad"})
    assert r.status_code == 429


def test_manual_review_keeps_original_and_excludes_from_model_ok(env) -> None:
    client, resp = _login_client(env)
    assert resp.status_code == 200
    rv = client.post("/api/tasks/tS6/captures/capS6/review", json={"action": "correct", "sn": "PF5VLFT4"})
    assert rv.status_code == 200, rv.text
    with env["db"].conn() as con:
        rows = con.execute(env["db"].select(env["db"].manual_reviews)).all()
    assert len(rows) == 1
    rec = env["db"].row_to_dict(rows[0])
    assert rec["original_sn"] == "PF5VLFT4" and rec["corrected_sn"] == "PF5VLFT4"
    assert rec["action"] == "correct" and rec["source"] == "human"
    # 原始预测未被覆盖
    with env["db"].conn() as con:
        res = con.execute(env["db"].select(env["db"].results).where(env["db"].results.c.capture_id == "capS6")).first()
    assert env["db"].row_to_dict(res)["predicted_sn"] == "PF5VLFT4"
    # 报告包含五板块；决策统计：人工修正不计入 model_ok
    rep = client.get("/api/tasks/tS6/report")
    assert rep.status_code == 200
    body = rep.json()
    assert "report" in body
    for key in ("completeness", "quality", "sn_consistency", "pending_review", "next_actions"):
        assert key in body["report"]
    summary = body["decision"]["summary"]
    assert summary.get("human_corrected") == 1
    assert summary.get("model_ok") == 0


def test_scan_yields_to_capture_and_health_responsive(env, monkeypatch) -> None:
    monkeypatch.setenv("REFLEXID_CSRF_DISABLE", "1")
    client, _ = _login_client(env)
    env["app"]._capture_inflight["on"] = True
    try:
        r = client.post(
            "/api/scan/frame",
            data={"mode": "single", "session": "s"},
            files={"file": ("f.jpg", _jpeg(), "image/jpeg")},
        )
        assert r.status_code == 200
        assert r.json().get("busy") is True
        # health 仍响应
        assert client.get("/api/health").status_code == 200
    finally:
        env["app"]._capture_inflight["on"] = False