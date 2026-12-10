"""测试辅助：生成合成图片。"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np


def make_text_image(
    text: str = "ABC123",
    width: int = 400,
    height: int = 100,
    bg: int = 255,
    fg: tuple[int, int, int] = (0, 0, 0),
) -> np.ndarray:
    """生成白底黑字图片。"""
    img = np.ones((height, width, 3), dtype=np.uint8) * bg
    font = cv2.FONT_HERSHEY_SIMPLEX
    text_size = cv2.getTextSize(text, font, 2.0, 3)[0]
    x = (width - text_size[0]) // 2
    y = (height + text_size[1]) // 2
    cv2.putText(img, text, (x, y), font, 2.0, fg, 3)
    return img


def make_constant_image(
    width: int = 100,
    height: int = 100,
    value: int = 128,
) -> np.ndarray:
    """生成常量图（用于测试除零保护）。"""
    return np.ones((height, width, 3), dtype=np.uint8) * value


def save_image(img: np.ndarray, path: str | os.PathLike) -> Path:
    """保存图片，支持中文路径。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(p.suffix or ".png", img)
    if ok:
        buf.tofile(str(p))
    return p


def make_corrupt_image(path: str | os.PathLike) -> Path:
    """写入损坏的图片文件。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"Not a valid image file")
    return p
