"""质量分析测试。"""

from __future__ import annotations

import csv

import pytest
import numpy as np

from backend.quality import (
    analyze_image,
    load_image,
    validate_region,
    imread_unicode,
    batch_analyze,
)

from tests.helpers import make_text_image, save_image, make_corrupt_image


class TestLoadImage:
    def test_valid_image(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "test.jpg")
        img = load_image(p)
        assert img is not None
        assert img.ndim == 3

    def test_corrupt_image_raises(self, tmp_path):
        p = make_corrupt_image(tmp_path / "corrupt.jpg")
        with pytest.raises(ValueError, match="无法读取"):
            load_image(p)

    def test_chinese_path(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "中文.jpg")
        img = load_image(p)
        assert img is not None


class TestValidateRegion:
    def test_valid(self):
        img = np.ones((100, 100, 3), dtype=np.uint8)
        x, y, w, h = validate_region(img, (10, 10, 50, 50))
        assert (x, y, w, h) == (10, 10, 50, 50)

    def test_zero_width(self):
        img = np.ones((100, 100, 3), dtype=np.uint8)
        with pytest.raises(ValueError, match="宽高必须为正"):
            validate_region(img, (0, 0, 0, 50))

    def test_out_of_bounds(self):
        img = np.ones((100, 100, 3), dtype=np.uint8)
        with pytest.raises(ValueError, match="超出图像边界"):
            validate_region(img, (0, 0, 200, 200))

    def test_negative_coords(self):
        img = np.ones((100, 100, 3), dtype=np.uint8)
        with pytest.raises(ValueError, match="超出图像边界"):
            validate_region(img, (-1, 0, 50, 50))


class TestAnalyzeImage:
    def test_full_image(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "t.jpg")
        result = analyze_image(p)
        assert "blur_score" in result
        assert "avg_brightness" in result
        assert "image_path" not in result  # 不泄露路径

    def test_with_region(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "t.jpg")
        result = analyze_image(p, sn_bbox=(50, 10, 100, 50))
        assert result["region_width"] == 100
        assert result["region_height"] == 50

    def test_invalid_region(self, tmp_path):
        p = save_image(make_text_image("ABC"), tmp_path / "t.jpg")
        with pytest.raises(ValueError):
            analyze_image(p, sn_bbox=(0, 0, 0, 0))


class TestBatchAnalyze:
    def test_batch(self, tmp_path):
        raw = tmp_path / "raw"
        save_image(make_text_image("A"), raw / "a.jpg")
        save_image(make_text_image("B"), raw / "b.jpg")
        out = tmp_path / "out.csv"
        summary = batch_analyze(raw, out)
        assert summary["analyzed"] == 2
        assert out.exists()

    def test_no_image_path_in_csv(self, tmp_path):
        raw = tmp_path / "raw"
        save_image(make_text_image("A"), raw / "a.jpg")
        out = tmp_path / "out.csv"
        batch_analyze(raw, out)
        with open(out, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            assert "image_path" not in (reader.fieldnames or [])


class TestExifOrientation:
    def test_exif_orientation_applied(self, tmp_path):
        """EXIF orientation=6 应被 ImageOps.exif_transpose 应用（宽高对调）。"""
        from PIL import Image

        img = Image.new("RGB", (300, 100), (128, 128, 128))
        exif = img.getexif()
        exif[0x0112] = 6  # 顺时针 90
        p = tmp_path / "rot.jpg"
        img.save(str(p), exif=exif)

        loaded = load_image(p)
        # 原 300x100 -> 旋转 90 后 100x300
        assert loaded.shape[1] == 100  # 宽
        assert loaded.shape[0] == 300  # 高

    def test_chinese_path_with_exif(self, tmp_path):
        from PIL import Image

        img = Image.new("RGB", (80, 40), (255, 255, 255))
        exif = img.getexif()
        exif[0x0112] = 6
        p = tmp_path / "中文旋转.jpg"
        img.save(str(p), exif=exif)

        loaded = load_image(p)
        # 原 80x40 -> 旋转后 40x80 -> ndarray shape (80, 40, 3)
        assert loaded.shape[:2] == (80, 40)
