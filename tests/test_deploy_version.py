"""部署版本注入与线上契约单测（不加载 OCR 模型）。

- 版本注入/解析为纯函数，零副作用；
- GET / 与 /api/health 用 TestClient 验证线上契约；
- 数据目录指向临时目录，避免污染仓库 data/。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.product.asset_version import (
    DEFAULT_VERSION,
    inject_asset_version,
    resolve_deploy_version,
)


def test_resolve_prefers_env() -> None:
    assert resolve_deploy_version({"REFLEXID_DEPLOY_VERSION": "abc123"}) == "abc123"


def test_resolve_falls_back_to_default() -> None:
    assert resolve_deploy_version({}) == DEFAULT_VERSION
    assert resolve_deploy_version({"REFLEXID_DEPLOY_VERSION": "   "}) == DEFAULT_VERSION


def test_inject_adds_version_to_bare_refs() -> None:
    html = (
        '<link rel="stylesheet" href="/static/css/app.css" />'
        '<script type="module" src="/static/js/app.js"></script>'
    )
    out = inject_asset_version(html, "v9")
    assert "/static/css/app.css?v=v9" in out
    assert "/static/js/app.js?v=v9" in out


def test_inject_replaces_existing_version() -> None:
    html = (
        '<link href="/static/css/app.css?v=old" />'
        '<script src="/static/js/app.js?v=old"></script>'
    )
    out = inject_asset_version(html, "new1")
    assert "?v=old" not in out
    assert out.count("?v=new1") == 2


def test_inject_leaves_other_refs() -> None:
    html = '<link rel="icon" href="/static/img/logo.svg" />'
    assert inject_asset_version(html, "v9") == html


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("REFLEXID_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("REFLEXID_DEPLOY_VERSION", "deploy-test-1")
    from backend.product import app as app_module

    return TestClient(app_module.app)


def test_health_reports_deploy_version(client) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["version"] == "deploy-test-1"


def test_index_injects_asset_version(client) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "/static/css/app.css?v=deploy-test-1" in resp.text
    assert "/static/js/app.js?v=deploy-test-1" in resp.text
