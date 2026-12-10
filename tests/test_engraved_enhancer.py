"""电镀/雕刻增强测试。"""

from __future__ import annotations

import pytest
import numpy as np

from backend.engraved_enhancer import (
    enhance_engraved_code,
    batch_enhance,
    _gradient_enhance,
)

from tests.helpers import (
    make_text_image,
    make_constant_image,
    save_image,
    make_corrupt_image,
)


class TestGradientEnhance:
    def test_constant_image_no_nan(self):
        """常量图增强不产生除零错误或 NaN。"""
        gray = np.ones((100, 100), dtype=np.uint8) * 128
        result = _gradient_enhance(gray)
        assert result is not None
        assert not np.any(np.isnan(result.astype(float)))
        assert result.dtype == np.uint8

    def test_constant_image_all_zero(self):
        gray = np.ones((50, 50), dtype=np.uint8) * 200
        result = _gradient_enhance(gray)
        assert np.all(result == 0)


class TestEnhanceEngraved:
    def test_corrupt_image_raises(self, tmp_path):
        p = make_corrupt_image(tmp_path / "bad.jpg")
        with pytest.raises(ValueError, match="无法读取"):
            enhance_engraved_code(p)

    def test_gradient_branch(self, tmp_path):
        p = save_image(make_text_image("ABC123"), tmp_path / "t.jpg")
        result = enhance_engraved_code(p, branch="gradient")
        assert result is not None
        assert result.dtype == np.uint8

    def test_clahe_branch(self, tmp_path):
        p = save_image(make_text_image("ABC123"), tmp_path / "t.jpg")
        result = enhance_engraved_code(p, branch="clahe")
        assert result is not None

    def test_original_branch(self, tmp_path):
        p = save_image(make_text_image("ABC123"), tmp_path / "t.jpg")
        result = enhance_engraved_code(p, branch="original")
        assert result is not None

    def test_save_success(self, tmp_path):
        p = save_image(make_text_image("ABC123"), tmp_path / "in.jpg")
        out = tmp_path / "enhanced" / "out.png"
        enhance_engraved_code(p, out, branch="gradient")
        assert out.exists()

    def test_chinese_path_save(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "中文.jpg")
        out = tmp_path / "增强结果" / "输出.png"
        enhance_engraved_code(p, out, branch="gradient")
        assert out.exists()

    def test_unknown_branch_raises(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "t.jpg")
        with pytest.raises(ValueError, match="未知增强分支"):
            enhance_engraved_code(p, branch="invalid")  # type: ignore[arg-type]


class TestBatchEnhance:
    def test_batch(self, tmp_path):
        raw = tmp_path / "raw"
        save_image(make_text_image("A"), raw / "a.jpg")
        save_image(make_text_image("B"), raw / "b.jpeg")
        out = tmp_path / "enhanced"
        summary = batch_enhance(raw, out, branch="gradient")
        assert summary["success"] == 2
        assert len(list(out.iterdir())) == 2

    def test_stem_suffix_naming(self, tmp_path):
        raw = tmp_path / "raw"
        save_image(make_text_image("A"), raw / "device1.png")
        out = tmp_path / "enhanced"
        batch_enhance(raw, out, branch="clahe")
        files = list(out.iterdir())
        assert any("device1_clahe" in f.name for f in files)
