"""电镀/雕刻 SN 码增强（实验性）。

提供三个明确分支:
    - original: 原图
    - clahe: 灰度 CLAHE
    - gradient: 梯度增强（实验对照，不宣称已实现定向光照补偿）

安全要点:
    - 避免对未解码图片执行 cvtColor。
    - 梯度最大值为零时避免除零；常量图返回明确处理结果，不制造 NaN。
    - 校验保存是否成功，创建输出目录。
    - 用 Path.stem 和 Path.suffix 处理文件名，不只替换 .jpg。
    - 不用真实 SN 选择增强分支，不覆盖原始图片。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from .quality import load_image

EnhanceBranch = Literal["original", "clahe", "gradient"]


def enhance_engraved_code(
    image_path: str | os.PathLike,
    output_path: str | os.PathLike | None = None,
    branch: EnhanceBranch = "gradient",
) -> np.ndarray:
    """增强电镀/雕刻 SN 码的可见度。

    参数:
        image_path: 输入图片路径。
        output_path: 输出路径，None 时不保存。
        branch: 增强分支（original/clahe/gradient）。

    返回:
        增强后的灰度图像。
    """
    img = load_image(image_path)  # 统一读取：Pillow + EXIF 方向 + 中文路径
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    if branch == "original":
        enhanced = gray
    elif branch == "clahe":
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)
    elif branch == "gradient":
        enhanced = _gradient_enhance(gray)
    else:
        raise ValueError(f"未知增强分支: {branch}")

    if output_path is not None:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        ok = cv2.imwrite(str(out), enhanced)
        if not ok:
            # 中文路径回退
            ok, buf = cv2.imencode(out.suffix or ".png", enhanced)
            if ok:
                buf.tofile(str(out))
                ok = True
        if not ok:
            raise RuntimeError(f"保存失败: {output_path}")

    return enhanced


def _gradient_enhance(gray: np.ndarray) -> np.ndarray:
    """梯度增强（实验对照）。

    梯度最大值为零时（常量图）返回全零图，避免除零和 NaN。
    不宣称已实现定向光照补偿。
    """
    denoised = cv2.bilateralFilter(gray, 9, 75, 75)
    grad_x = cv2.Sobel(denoised, cv2.CV_64F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(denoised, cv2.CV_64F, 0, 1, ksize=3)
    grad_magnitude = np.sqrt(grad_x**2 + grad_y**2)

    max_val = grad_magnitude.max()
    if max_val == 0:
        # 常量图：梯度全零，返回全零 uint8 图（明确处理结果，不制造 NaN）
        return np.zeros_like(gray)

    grad_normalized = np.uint8(255 * grad_magnitude / max_val)

    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(grad_normalized)

    _, binary = cv2.threshold(
        enhanced, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    return binary


def batch_enhance(
    input_dir: str | os.PathLike,
    output_dir: str | os.PathLike,
    filenames: list[str] | None = None,
    branch: EnhanceBranch = "gradient",
) -> dict:
    """批量增强图片。

    保留输入目录结构避免重名覆盖。
    用 Path.stem 和 Path.suffix 处理文件名。
    不覆盖原始图片（输出到独立目录）。
    """
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    success = 0
    errors: list[dict] = []

    if filenames is None:
        filenames = sorted(
            f for f in os.listdir(str(input_path))
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".bmp"))
        )

    for filename in filenames:
        in_file = input_path / filename
        if not in_file.exists():
            errors.append({"filename": filename, "error": "文件不存在"})
            continue

        # 用 stem + suffix 处理文件名，不只替换 .jpg
        p = Path(filename)
        out_name = f"{p.stem}_{branch}{p.suffix or '.png'}"
        out_file = output_path / out_name

        try:
            enhance_engraved_code(in_file, out_file, branch=branch)
            success += 1
        except Exception as e:
            errors.append({"filename": filename, "error": str(e)})

    return {"success": success, "errors": errors}


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        enhance_engraved_code(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        print("用法: python -m backend.engraved_enhancer <input> [output]")
