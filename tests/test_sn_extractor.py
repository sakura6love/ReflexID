"""SN 提取区域校验测试（不联网，使用 FakeEngine）。"""

from __future__ import annotations

import numpy as np

from backend.ocr_engine import OCRDetection, OCRResult
from backend.sn_extractor import extract_sn_from_region


class FakeEngine:
    def __init__(self, text: str = "ABC123"):
        self.text = text
        self.calls = []

    def predict(self, image):
        self.calls.append(getattr(image, "shape", None))
        return OCRResult(
            detections=[OCRDetection(
                text=self.text, score=0.9, quad=[[0, 0], [1, 0], [1, 1], [0, 1]],
            )],
            status="ok",
            raw_texts=[self.text],
        )


def img() -> np.ndarray:
    return np.ones((100, 200, 3), dtype=np.uint8) * 255


class TestRegionValidation:
    def test_none_region_whole_image(self):
        e = FakeEngine()
        r = extract_sn_from_region(e, img(), None)
        assert r.status == "ok"
        assert r.predicted_sn == "ABC123"

    def test_valid_region_crops(self):
        e = FakeEngine()
        r = extract_sn_from_region(e, img(), (10, 10, 50, 40))
        assert r.status == "ok"
        # 传入的是裁剪后的 ROI：shape=(h, w, 3)
        assert e.calls[0][0] == 40  # 高
        assert e.calls[0][1] == 50  # 宽

    def test_negative_x_region_error(self):
        e = FakeEngine()
        r = extract_sn_from_region(e, img(), (-5, 0, 10, 10))
        assert r.status == "error"
        assert e.calls == []

    def test_zero_width_region_error(self):
        e = FakeEngine()
        r = extract_sn_from_region(e, img(), (0, 0, 0, 10))
        assert r.status == "error"
        assert e.calls == []

    def test_out_of_bounds_region_error(self):
        e = FakeEngine()
        r = extract_sn_from_region(e, img(), (0, 0, 9999, 50))
        assert r.status == "error"
        assert e.calls == []
