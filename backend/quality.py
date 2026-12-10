"""图像质量特征分析。

质量指标只称作清晰度／亮度特征，不能直接说是 OCR 正确概率。
统一用 Pillow 从原文件读取，执行 EXIF 方向校正，支持 Windows 中文路径。
"""

from __future__ import annotations

import csv
import os
from pathlib import Path

import cv2
import numpy as np


class ImageTooLargeError(ValueError):
    """图片像素数超限（解码为数组前由图片头尺寸判定）。"""


def imread_unicode(path: str | os.PathLike) -> np.ndarray | None:
    """用 np.fromfile + imdecode 读取图片，支持 Windows 中文路径（不处理 EXIF）。

    仅用于无需方向校正的简单场景；需要 EXIF 方向时用 load_image()。
    """
    path = str(path)
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except (FileNotFoundError, OSError):
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def load_image(
    path: str | os.PathLike,
    max_pixels: int | None = None,
) -> np.ndarray:
    """从原文件用 Pillow 读取，执行 EXIF 方向校正，返回 BGR ndarray。

    在完整解码为数组前，用图片头尺寸检查像素上限（max_pixels）。
    中文路径由 Pillow 原生支持。

    抛出:
        ImageTooLargeError: 像素数超过 max_pixels（解码前判定）。
        ValueError: 无法打开或解码图片。错误信息不包含完整路径，避免泄露。
    """
    from PIL import Image, ImageOps

    try:
        im = Image.open(str(path))
    except Exception as e:  # noqa: BLE001 - 统一转为 ValueError
        raise ValueError("无法读取或解码图片") from e

    try:
        w, h = im.size
        if max_pixels is not None and w * h > max_pixels:
            raise ImageTooLargeError(f"图片像素数超限: {w}x{h}")
        transposed = ImageOps.exif_transpose(im)
        arr = np.array(transposed.convert("RGB"))
    except ImageTooLargeError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError("无法读取或解码图片") from e
    finally:
        im.close()

    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def validate_region(
    image: np.ndarray,
    region: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """校验区域坐标。

    抛出:
        ValueError: 坐标非整数、宽高非正、区域超出图像边界。
    """
    x, y, w, h = region
    for name, val in (("x", x), ("y", y), ("width", w), ("height", h)):
        if not isinstance(val, (int, np.integer)):
            raise ValueError(f"区域 {name} 必须是整数: {val}")
    if w <= 0 or h <= 0:
        raise ValueError(f"区域宽高必须为正: w={w}, h={h}")
    img_h, img_w = image.shape[:2]
    if x < 0 or y < 0 or x + w > img_w or y + h > img_h:
        raise ValueError(
            f"区域超出图像边界: region=({x},{y},{w},{h}), "
            f"image=({img_w}x{img_h})"
        )
    return int(x), int(y), int(w), int(h)


def analyze_image(
    image_path: str | os.PathLike | np.ndarray,
    sn_bbox: tuple[int, int, int, int] | None = None,
) -> dict:
    """分析单张图片的清晰度／亮度特征。

    返回的指标是图像特征，不直接代表 OCR 正确概率。
    image_path 可为图片路径，或已解码的 BGR ndarray（避免重复解码。
    """
    if isinstance(image_path, np.ndarray):
        image = image_path
    else:
        image = load_image(image_path)

    if sn_bbox is not None:
        x, y, w, h = validate_region(image, sn_bbox)
        working_img = image[y : y + h, x : x + w]
    else:
        working_img = image

    if working_img.size == 0:
        raise ValueError("分析区域为空")

    gray = cv2.cvtColor(working_img, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(working_img, cv2.COLOR_BGR2HSV)

    # 清晰度特征：Laplacian 方差（值越大越清晰）
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    # 亮度特征：过曝像素比例
    overexposed_ratio = float(np.mean(gray > 245))

    # 高光（反光候选）：亮度高且饱和度低
    brightness = hsv[:, :, 2]
    saturation = hsv[:, :, 1]
    highlight_mask = (brightness > 240) & (saturation < 45)
    highlight_ratio = float(np.mean(highlight_mask))

    # 平均亮度
    avg_brightness = float(np.mean(gray))

    return {
        "blur_score": blur_score,
        "overexposed_ratio": overexposed_ratio,
        "highlight_ratio": highlight_ratio,
        "avg_brightness": avg_brightness,
        "region_width": int(working_img.shape[1]),
        "region_height": int(working_img.shape[0]),
    }


def batch_analyze(
    input_dir: str | os.PathLike,
    output_csv: str | os.PathLike,
) -> dict:
    """批量分析文件夹中的所有图片。

    输出 CSV 不包含 image_path 绝对路径字段，仅保留 filename。
    """
    input_path = Path(input_dir)
    output_path = Path(output_csv)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    errors: list[dict] = []

    for filename in sorted(os.listdir(str(input_path))):
        if not filename.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
            continue
        img_path = input_path / filename
        try:
            result = analyze_image(img_path)
            result["filename"] = filename
            results.append(result)
        except Exception as e:
            errors.append({"filename": filename, "error": str(e)})

    fieldnames = [
        "filename",
        "blur_score",
        "overexposed_ratio",
        "highlight_ratio",
        "avg_brightness",
        "region_width",
        "region_height",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    return {
        "analyzed": len(results),
        "errors": len(errors),
        "error_details": errors,
    }


if __name__ == "__main__":
    import sys

    raw = sys.argv[1] if len(sys.argv) > 1 else "dataset/raw"
    out = sys.argv[2] if len(sys.argv) > 2 else "dataset/results/quality_analysis.csv"
    summary = batch_analyze(raw, out)
    print(f"分析完成: {summary['analyzed']} 张成功, {summary['errors']} 张失败")
    for e in summary["error_details"]:
        print(f"  失败: {e['filename']}: {e['error']}")
