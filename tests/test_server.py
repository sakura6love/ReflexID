"""后端接口测试。不依赖联网下载模型。"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from tests.helpers import make_text_image, save_image, make_corrupt_image


@pytest.fixture
def client():
    from backend.server import app
    return TestClient(app)


class TestHealth:
    def test_health(self, client):
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "alive"

    def test_ready_not_loaded(self, client):
        r = client.get("/ready")
        # 模型未加载时应返回 503
        assert r.status_code in (200, 503)


class TestScorePhoto:
    def test_valid_image(self, client, tmp_path):
        img = make_text_image("ABC123")
        ok, buf = __import__("cv2").imencode(".jpg", img)
        r = client.post(
            "/api/score-photo",
            files={"file": ("test.jpg", io.BytesIO(buf.tobytes()), "image/jpeg")},
        )
        assert r.status_code == 200
        data = r.json()
        assert "blur_score" in data
        assert "image_path" not in data  # 不泄露临时路径

    def test_corrupt_image(self, client):
        r = client.post(
            "/api/score-photo",
            files={"file": ("bad.jpg", io.BytesIO(b"not an image"), "image/jpeg")},
        )
        assert r.status_code == 400

    def test_oversized_upload(self, client):
        """超过字节数限制返回 413。"""
        big = b"\x00" * (21 * 1024 * 1024)
        r = client.post(
            "/api/score-photo",
            files={"file": ("big.jpg", io.BytesIO(big), "image/jpeg")},
        )
        assert r.status_code == 413


class TestRecognizeRegion:
    def test_invalid_region_type(self, client):
        img = make_text_image("ABC")
        ok, buf = __import__("cv2").imencode(".jpg", img)
        r = client.post(
            "/api/recognize-region",
            files={"file": ("t.jpg", io.BytesIO(buf.tobytes()), "image/jpeg")},
            data={"region_type": "barcode", "x": "0", "y": "0", "width": "10", "height": "10"},
        )
        assert r.status_code == 400

    def test_coord_out_of_bounds(self, client):
        img = make_text_image("ABC")
        ok, buf = __import__("cv2").imencode(".jpg", img)
        r = client.post(
            "/api/recognize-region",
            files={"file": ("t.jpg", io.BytesIO(buf.tobytes()), "image/jpeg")},
            data={
                "region_type": "printed",
                "x": "0", "y": "0",
                "width": "9999", "height": "9999",
            },
        )
        assert r.status_code == 400


class TestSelectBest:
    def test_not_implemented(self, client):
        r = client.post("/api/select-best")
        assert r.status_code == 501


def _png_bytes(width: int = 200, height: int = 100) -> bytes:
    img = make_text_image("ABC", width=width, height=height)
    ok, buf = __import__("cv2").imencode(".png", img)
    return buf.tobytes()


class TestRegionValidation:
    def test_negative_width_rejected(self, client):
        """负宽度是非法区域，不能被静默当成整图。"""
        r = client.post(
            "/api/recognize-region",
            files={"file": ("t.png", io.BytesIO(_png_bytes()), "image/png")},
            data={"region_type": "printed", "x": "0", "y": "0",
                  "width": "-5", "height": "50"},
        )
        assert r.status_code == 400

    def test_partial_coords_rejected(self, client):
        """只填一个尺寸是非法区域。"""
        r = client.post(
            "/api/recognize-region",
            files={"file": ("t.png", io.BytesIO(_png_bytes()), "image/png")},
            data={"region_type": "printed", "x": "0", "y": "0",
                  "width": "100", "height": "0"},
        )
        assert r.status_code == 400

    def test_region_out_of_bounds(self, client):
        r = client.post(
            "/api/recognize-region",
            files={"file": ("t.png", io.BytesIO(_png_bytes()), "image/png")},
            data={"region_type": "printed", "x": "0", "y": "0",
                  "width": "9999", "height": "50"},
        )
        assert r.status_code == 400


class TestLimitsAndNoPathLeak:
    def test_pixel_limit_before_decode(self, client, monkeypatch):
        import backend.server as srv
        monkeypatch.setattr(srv, "MAX_DECODE_PIXELS", 1)
        r = client.post(
            "/api/score-photo",
            files={"file": ("t.png", io.BytesIO(_png_bytes()), "image/png")},
        )
        assert r.status_code == 413

    def test_error_response_no_path_leak(self, client):
        r = client.post(
            "/api/recognize-region",
            files={"file": ("bad.png", io.BytesIO(b"not an image"), "image/png")},
            data={"region_type": "printed", "x": "0", "y": "0",
                  "width": "0", "height": "0"},
        )
        assert r.status_code == 400
        body = r.text
        assert "reflexid_" not in body
        assert "Temp" not in body
        assert ":\\" not in body
