"""双码融合（实验性，暂不接入默认识别流程）。

现有固定坐标贴图方法不能称为已配准融合。
默认展示原图及各帧裁剪图；合成预览明确标记"处理预览"，保存来源映射，
不替代原始证据。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np

from .quality import imread_unicode


def crop_regions(
    image_path: str | os.PathLike,
    regions: dict[str, tuple[int, int, int, int]],
    output_dir: str | os.PathLike | None = None,
) -> dict:
    """从图片裁剪指定区域，默认展示原图及各帧裁剪图。

    参数:
        image_path: 输入图片。
        regions: {region_name: (x, y, w, h)}。
        output_dir: 输出目录，None 时不保存。

    返回:
        {region_name: ndarray} 和来源映射。
    """
    img = imread_unicode(image_path)
    if img is None:
        raise ValueError(f"无法读取图片: {image_path}")

    result: dict[str, np.ndarray] = {}
    source_map: dict[str, dict] = {
        "original": {"path": str(image_path), "type": "original"}
    }

    for name, (x, y, w, h) in regions.items():
        if w <= 0 or h <= 0:
            continue
        img_h, img_w = img.shape[:2]
        if x < 0 or y < 0 or x + w > img_w or y + h > img_h:
            continue
        crop = img[y : y + h, x : x + w].copy()
        result[name] = crop
        source_map[name] = {
            "path": str(image_path),
            "type": "crop",
            "region": [int(x), int(y), int(w), int(h)],
        }

    if output_dir is not None:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        p = Path(image_path)
        for name, crop in result.items():
            out_name = f"{p.stem}_{name}{p.suffix or '.png'}"
            ok, buf = cv2.imencode(p.suffix or ".png", crop)
            if ok:
                buf.tofile(str(out / out_name))
        # 保存来源映射
        with open(out / "source_map.json", "w", encoding="utf-8") as f:
            json.dump(source_map, f, ensure_ascii=False, indent=2)

    return {"crops": result, "source_map": source_map}


def create_preview_mosaic(
    image_paths: Sequence[str | os.PathLike],
    regions: dict[str, tuple[int, int, int, int]],
    output_path: str | os.PathLike,
) -> dict:
    """生成处理预览拼图（实验性，不替代原始证据）。

    明确标记为"处理预览"。固定坐标贴图，不称为已配准融合。
    保存来源映射。
    """
    images = []
    source_map: list[dict] = []
    for path in image_paths:
        img = imread_unicode(path)
        if img is not None:
            images.append(img)
            source_map.append({"path": str(path), "type": "original"})

    if not images:
        raise ValueError("无可用图片")

    # 简单横向拼接作为预览
    max_h = max(img.shape[0] for img in images)
    resized = []
    for img in images:
        h, w = img.shape[:2]
        if h < max_h:
            pad = np.zeros(
                (max_h - h, w, 3), dtype=np.uint8
            )
            img = np.vstack([img, pad])
        resized.append(img)
    mosaic = np.hstack(resized)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(out.suffix or ".png", mosaic)
    if ok:
        buf.tofile(str(out))

    # 保存来源映射
    map_path = out.with_name(out.stem + "_source_map.json")
    with open(map_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "type": "processing_preview",
                "warning": "处理预览，不替代原始证据",
                "sources": source_map,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    return {
        "preview_path": str(out),
        "source_map_path": str(map_path),
        "frame_count": len(images),
        "experimental": True,
    }


# 旧版 fuse_dual_code 已移除：固定坐标贴图不能称为已配准融合。
# 如需配准融合，需实现真正的图像配准算法（特征点匹配 + 仿射变换）。
