"""OCR 引擎解析与加载测试（不联网，不加载模型）。"""

from __future__ import annotations

import numpy as np
import pytest

from backend.ocr_engine import OCREngine


def poly(a: float):
    return [[a, 0], [a + 10, 0], [a + 10, 5], [a, 5]]


class TestParseResult:
    def test_uses_rec_polys_not_dt_polys(self):
        """坐标必须来自 rec_polys（与 rec_texts 对应），不是 dt_polys。"""
        e = OCREngine()
        raw = [{
            "res": {
                "rec_texts": ["AB", "CD"],
                "rec_scores": [0.9, 0.8],
                "rec_polys": [poly(100), poly(200)],  # 识别框
                "dt_polys": [poly(0)],  # 检测框（数量/坐标不同）
            }
        }]
        r = e._parse_result(raw)
        assert r.status == "ok"
        assert len(r.detections) == 2
        assert r.detections[0].quad[0][0] == 100.0
        assert r.detections[1].quad[0][0] == 200.0

    def test_length_mismatch_scores_raises(self):
        e = OCREngine()
        raw = [{"res": {
            "rec_texts": ["A", "B"],
            "rec_scores": [0.9],
            "rec_polys": [poly(0), poly(10)],
        }}]
        with pytest.raises(ValueError, match="rec_scores"):
            e._parse_result(raw)

    def test_missing_rec_polys_raises(self):
        e = OCREngine()
        raw = [{"res": {"rec_texts": ["A"], "rec_scores": [0.9]}}]
        with pytest.raises(ValueError, match="rec_polys"):
            e._parse_result(raw)

    def test_missing_res_raises(self):
        e = OCREngine()
        with pytest.raises(ValueError):
            e._parse_result([{"foo": 1}])

    def test_empty_result(self):
        e = OCREngine()
        r = e._parse_result([])
        assert r.status == "empty"


class TestPredictConvertsStructureError:
    def test_predict_structure_error_status(self):
        class BadOcr:
            def predict(self, image):
                return [{"res": {"rec_texts": ["A"]}}]  # 缺 rec_scores/rec_polys

        e = OCREngine()
        e._loaded = True
        e._ocr = BadOcr()
        r = e.predict(np.zeros((10, 10, 3), dtype=np.uint8))
        assert r.status == "error"
        assert r.error_type == "ValueError"


class TestLoadLock:
    def test_has_separate_load_lock(self):
        e = OCREngine()
        assert hasattr(e, "_load_lock")
        assert hasattr(e, "_infer_lock")
        assert e._load_lock is not e._infer_lock
