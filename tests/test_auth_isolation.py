"""两个独立用户的数据隔离测试（临时 SQLite，不触碰线上数据）。

覆盖：任务列表 / 详情 / 图片 / 报告 / 导出 / 删除 / 上传 的越权防护；
以及管理员跨用户可见、未登录拒绝、登出失效。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image
from fastapi.testclient import TestClient


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (20, 40, 80)).save(buf, "JPEG")
    return buf.getvalue()


def _make_jpeg(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (80, 60), (20, 40, 80)).save(path, "JPEG")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_url = "sqlite:///" + str(tmp_path / "auth.db")
    monkeypatch.setenv("REFLEXID_DATABASE_URL", db_url)
    monkeypatch.setenv("REFLEXID_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REFLEXID_DEPLOY_VERSION", "authtest")
    from backend.product import auth, db

    db._engine = None
    db.ensure_schema()
    uploads = tmp_path / "data" / "uploads"
    thumbs = tmp_path / "data" / "thumbs"
    with db.conn() as con:
        alice = db.create_user(con, "alice", auth.hash_password("pw-a"), "courier")
        bob = db.create_user(con, "bob", auth.hash_password("pw-b"), "courier")
        root = db.create_user(con, "root", auth.hash_password("pw-r"), "admin")

    def mk_task(owner_id: str, task_id: str) -> None:
        image_path = uploads / task_id / f"cap-{task_id}.jpg"
        thumb_path = thumbs / task_id / f"cap-{task_id}.jpg"
        _make_jpeg(image_path)
        _make_jpeg(thumb_path)
        now = db.now_iso()
        with db.conn() as con:
            con.execute(db.tasks.insert().values(
                id=task_id, template_key="laptop_fz_2026", template_name="t", device_model="",
                delivery_type="", region_rule="", status="collecting", note="", owner_id=owner_id,
                created_at=now, updated_at=now,
            ))
            con.execute(db.task_items.insert().values(
                task_id=task_id, item_key="package_sn", label="包装", hint="", kind="sn",
                required=1, seq=1, state="ok",
            ))
            con.execute(db.captures.insert().values(
                id=f"cap-{task_id}", task_id=task_id, item_key="package_sn", mode="single",
                image_path=str(image_path), thumb_path=str(thumb_path), width=80, height=60,
                quality="{}", created_at=now,
            ))
            con.execute(db.results.insert().values(
                capture_id=f"cap-{task_id}", task_id=task_id, item_key="package_sn",
                predicted_sn="PF5VLFT4", candidates="[]", raw_texts="[]", status="ok",
                score="0.9", orientation=0, elapsed_ms=10, engine="test", created_at=now,
            ))

    mk_task(alice, "taskA")
    mk_task(bob, "taskB")
    with db.conn() as con:
        tokens = {
            "alice": auth.login(con, "alice", "pw-a")["token"],
            "bob": auth.login(con, "bob", "pw-b")["token"],
            "root": auth.login(con, "root", "pw-r")["token"],
        }
    from backend.product import app as app_module

    return {"app": app_module, "tokens": tokens, "db": db}


def _client(env, who: str) -> TestClient:
    client = TestClient(env["app"].app)
    client.cookies.set("rx_session", env["tokens"][who])
    return client


def test_requires_login(env) -> None:
    assert TestClient(env["app"].app).get("/api/tasks").status_code == 401


def test_list_only_own(env) -> None:
    ids = [t["id"] for t in _client(env, "alice").get("/api/tasks").json()["tasks"]]
    assert "taskA" in ids and "taskB" not in ids


def test_detail_isolation(env) -> None:
    alice = _client(env, "alice")
    assert alice.get("/api/tasks/taskA").status_code == 200
    assert alice.get("/api/tasks/taskB").status_code in (403, 404)


def test_image_isolation(env) -> None:
    assert _client(env, "alice").get("/api/tasks/taskA/captures/cap-taskA/image").status_code == 200
    assert _client(env, "bob").get("/api/tasks/taskA/captures/cap-taskA/image").status_code in (403, 404)


def test_report_and_export_isolation(env) -> None:
    alice, bob = _client(env, "alice"), _client(env, "bob")
    assert alice.get("/api/tasks/taskA/report").status_code == 200
    assert bob.get("/api/tasks/taskA/report").status_code in (403, 404)
    assert alice.get("/api/tasks/taskA/export").status_code == 200
    assert bob.get("/api/tasks/taskA/export").status_code in (403, 404)


def test_upload_requires_ownership(env) -> None:
    # bob 向 A 的任务上传合法图片应被 403 拒绝（归属校验先于识别）
    resp = _client(env, "bob").post(
        "/api/tasks/taskA/captures",
        data={"item_key": "package_sn", "mode": "single", "region": ""},
        files={"file": ("x.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert resp.status_code == 403


def test_delete_isolation(env) -> None:
    assert _client(env, "bob").delete("/api/tasks/taskA").status_code in (403, 404)
    assert _client(env, "alice").delete("/api/tasks/taskA").status_code == 200
    assert "taskA" not in [t["id"] for t in _client(env, "alice").get("/api/tasks").json()["tasks"]]


def test_admin_sees_all(env) -> None:
    ids = [t["id"] for t in _client(env, "root").get("/api/tasks").json()["tasks"]]
    assert "taskA" in ids and "taskB" in ids


def test_logout_invalidates_session(env) -> None:
    client = _client(env, "alice")
    assert client.get("/api/auth/me").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    # 登出后同一客户端应 401
    assert client.get("/api/auth/me").status_code == 401


def test_admin_diagnostics_redacted(env) -> None:
    resp = _client(env, "root").get("/api/admin/diagnostics")
    assert resp.status_code == 200
    body = resp.json()
    assert body["db"]["connected"] is True
    assert body["cache"]["backend"] == "memory"
    # 不返回密码/完整连接串
    text = resp.text.lower()
    assert "password" not in text and "sqlite:///" not in text


def test_non_admin_diagnostics_forbidden(env) -> None:
    assert _client(env, "alice").get("/api/admin/diagnostics").status_code == 403


def test_retake_recomputes_decision(env, monkeypatch) -> None:
    # 补拍走 upload 路径（app.py:512 删除旧决策）→ 报告按最新采集重算
    from backend.product import app as app_module

    monkeypatch.setattr(app_module, "recognize", lambda *a, **k: {
        "status": "ok", "predicted_sn": "PF5VLFT4", "candidates": [], "raw_texts": [],
        "score": 0.9, "orientation": 0, "elapsed_ms": 10, "facts": {}, "plausible": True, "tries": [],
    }, raising=False)
    alice = _client(env, "alice")
    assert alice.post("/api/tasks/taskA/decide").status_code == 200
    db = env["db"]
    with db.conn() as con:
        before = con.execute(
            db.select(db.func.count()).select_from(db.decisions).where(db.decisions.c.task_id == "taskA")
        ).scalar()
    assert before >= 1
    # 补拍一张新图（走 upload_capture → 触发删除旧决策）
    resp = alice.post(
        "/api/tasks/taskA/captures",
        data={"item_key": "package_sn", "mode": "single", "region": ""},
        files={"file": ("retake.jpg", _jpeg_bytes(), "image/jpeg")},
    )
    assert resp.status_code == 200
    with db.conn() as con:
        after = con.execute(
            db.select(db.func.count()).select_from(db.decisions).where(db.decisions.c.task_id == "taskA")
        ).scalar()
    assert after == 0  # 补拍后旧决策已删
    # 重新核验 → 仅保留按最新采集重算的一条
    assert alice.post("/api/tasks/taskA/decide").status_code == 200
    with db.conn() as con:
        final = con.execute(
            db.select(db.func.count()).select_from(db.decisions).where(db.decisions.c.task_id == "taskA")
        ).scalar()
    assert final == 1
