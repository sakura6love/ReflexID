"""第七阶段：OCR 并发闸门独立验证（不压生产）。验证占位互斥/超时释放、health 不被 OCR 闸门阻塞。"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.product import app as app_module


def test_semaphore_exclusive_and_timeout_release():
    """与 app 使用同一模式：Semaphore(1) 互斥；等待超时应超时；释放后可再获取。"""

    async def scenario(sem):
        await sem.acquire()
        assert sem.locked()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(sem.acquire(), timeout=0.05)
        sem.release()
        assert not sem.locked()

    asyncio.run(scenario(asyncio.Semaphore(1)))


def test_health_responsive_when_ocr_gate_locked(monkeypatch):
    """OCR 闸门锁定（Semaphore(0) 不可获取）时，/api/health 仍应即时响应。"""
    monkeypatch.setenv("REFLEXID_CSRF_DISABLE", "1")
    monkeypatch.setattr(app_module, "_ocr_sem", asyncio.Semaphore(0))
    client = TestClient(app_module.app)
    assert client.get("/api/health").status_code == 200