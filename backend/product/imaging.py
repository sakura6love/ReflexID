"""图像处理：解码、质量指标、缩略图、SN 区域归一化。

质量指标只描述图像本身（亮度、反光、清晰度），不解释为 OCR 正确概率。
"""

from __future__ import annotations

import io
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_PIXELS = 40_000_000


class ImageRejected(ValueError):
    """图片无法使用（超限 / 非图片 / 空图）。"""


def decode(data: bytes, max_pixels: int = MAX_PIXELS) -> np.ndarray:
    """字节流 → BGR ndarray，处理 EXIF 方向，限制像素数。"""
    if not data:
        raise ImageRejected("空图片")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            width, height = probe.size
            if width * height > max_pixels:
                raise ImageRejected(f"图片像素过大（{width}×{height}），请先缩小")
            probe = ImageOps.exif_transpose(probe)
            rgb = probe.convert("RGB")
    except ImageRejected:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ImageRejected("无法解码图片，请上传 JPEG / PNG") from exc
    arr = np.asarray(rgb)
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def luma(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def quality_metrics(img: np.ndarray) -> dict:
    """亮度、对比度、高光占比、暗部占比、清晰度。"""
    gray = luma(img)
    # 统计前缩小，保证 4G 机器上开销可忽略
    small = gray
    if max(gray.shape) > 720:
        scale = 720 / max(gray.shape)
        small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    mean = float(small.mean())
    std = float(small.std())
    glare = float((small >= 249).mean())
    dark = float((small <= 42).mean())
    lap = cv2.Laplacian(small, cv2.CV_64F, ksize=3)
    sharpness = float(lap.var())

    return {
        "brightness": round(mean, 2),
        "contrast": round(std, 2),
        "glare_ratio": round(glare, 4),
        "dark_ratio": round(dark, 4),
        "sharpness": round(sharpness, 1),
    }


def quality_verdict(metrics: dict) -> dict:
    """把指标翻译成可执行结论（阈值是启发式，不是概率）。"""
    issues: list[str] = []
    if metrics["brightness"] < 55:
        issues.append("too_dark")
    if metrics["glare_ratio"] > 0.045:
        issues.append("glare")
    if metrics["sharpness"] < 42:
        issues.append("blurry")
    if metrics["brightness"] > 205 and metrics["contrast"] < 28:
        issues.append("overexposed")
    level = "ok" if not issues else ("bad" if len(issues) >= 2 else "warn")
    return {"level": level, "issues": issues, "metrics": metrics}


def resize_max(img: np.ndarray, max_side: int) -> np.ndarray:
    h, w = img.shape[:2]
    if max(h, w) <= max_side:
        return img
    scale = max_side / max(h, w)
    return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)


def encode_jpeg(img: np.ndarray, quality: int = 82) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise ImageRejected("图片编码失败")
    return buf.tobytes()


def save_image(img: np.ndarray, path: Path, quality: int = 90) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() in (".jpg", ".jpeg"):
        path.write_bytes(encode_jpeg(img, quality))
    else:
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            raise ImageRejected("图片编码失败")
        path.write_bytes(buf.tobytes())


def make_thumb(img: np.ndarray, max_side: int = 420) -> np.ndarray:
    return resize_max(img, max_side)


def box_angle(quad: list[list[float]]) -> float:
    """估算文字行方向（度，0 表示水平）。"""
    if len(quad) < 2:
        return 0.0
    (x0, y0), (x1, y1) = quad[0], quad[1]
    dx, dy = x1 - x0, y1 - y0
    if dx == 0 and dy == 0:
        return 0.0
    angle = math.degrees(math.atan2(dy, dx))
    while angle <= -90:
        angle += 180
    while angle > 90:
        angle -= 180
    return round(angle, 1)


def quad_to_bbox(quad: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in quad]
    ys = [p[1] for p in quad]
    return min(xs), min(ys), max(xs), max(ys)
