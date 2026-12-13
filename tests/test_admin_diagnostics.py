"""管理员云服务状态页 /api/admin/diagnostics 测试：权限、六类真实指标、降级呈现、脱敏。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("REFLEXID_DATABASE_URL", "sqlite:///" + str(tmp_path / "diag.db"))
    monkeypatch.setenv("REFLEXID_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REFLEXID_DEPLOY_VERSION", "diagtest")
    monkeypatch.delenv("REDIS_URL", raising=False)
    from backend.product import auth, db
    from backend.product import session_cache as sc

    sc._cache = None
    sc.reset_stats()
    db._engine = None
    db.ensure_schema()
    with db.conn() as con:
        db.create_user(con, "admin", auth.hash_password("pw-r"), "admin")
        db.create_user(con, "courier", auth.hash_password("pw-c"), "courier")
    with db.conn() as con:
        ta = auth.login(con, "admin", "pw-r")["token"]
        tc = auth.login(con, "courier", "pw-c")["token"]
    from backend.product import app as app_module

    return {"app": app_module, "admin": ta, "courier": tc, "sc": sc}


def _c(env, token=None):
    client = TestClient(env["app"].app)
    if token:
        client.cookies.set("rx_session", token)
    return client


def test_diagnostics_requires_admin(env) -> None:
    assert _c(env).get("/api/admin/diagnostics").status_code == 401
    assert _c(env, env["courier"]).get("/api/admin/diagnostics").status_code == 403
    assert _c(env, env["admin"]).get("/api/admin/diagnostics").status_code == 200


def test_diagnostics_six_metrics_and_degrade(env) -> None:
    body = _c(env, env["admin"]).get("/api/admin/diagnostics").json()
    for key in ["db_backend", "redis_status", "cache_hits", "cache_misses", "ocr",
                "deploy_version", "last_infer_ms", "last_infer_at"]:
        assert key in body
    assert body["redis_status"]["backend"] == "memory"
    assert body["redis_status"]["connected"] is False
    assert body["redis_configured"] is False
    assert body["ocr"]["det"] and body["ocr"]["rec"]
    assert isinstance(body["cache_hits"], int) and isinstance(body["cache_misses"], int)


def test_diagnostics_redacted(env) -> None:
    text = _c(env, env["admin"]).get("/api/admin/diagnostics").text.lower()
    assert "password" not in text
    assert "redis://" not in text
    assert "sqlite:///" not in text


def test_last_infer_from_real_var(env, monkeypatch) -> None:
    # 仅验证字段来自真实运行变量（真实识别时由 upload_capture 写入）
    monkeypatch.setattr(env["app"], "_last_infer_ms", 137)
    monkeypatch.setattr(env["app"], "_last_infer_at", "2026-12-13T00:00:00")
    body = _c(env, env["admin"]).get("/api/admin/diagnostics").json()
    assert body["last_infer_ms"] == 137
    assert body["last_infer_at"] == "2026-12-13T00:00:00"
