"""测试全局：默认关闭 CSRF 强制（既有 TestClient 测试用），CSRF 专项测试会自行开启校验。"""

import pytest


@pytest.fixture(autouse=True)
def _disable_csrf_for_tests(monkeypatch):
    monkeypatch.setenv("REFLEXID_CSRF_DISABLE", "1")
    yield