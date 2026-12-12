"""SN 提取模块。

predicted_sn 必须由本模块独立产生，不得用真值在候选中搜索正确答案。
不得把整图所有文字拼接后与真值比较。

第一版处理方式：用户或标注指定仅含 SN 值的区域（裁剪图或坐标）。
- region is None：整图识别（需已裁剪到 SN 区域）。
- region 非 None：必须是合法区域，统一调用 validate_region() 校验，非法直接返回 error，
  不会被静默改成整图识别，越界也不会被截短。
- 出现多个无法消歧的候选时返回 ambiguous，不盲目取分数最高者。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from .ocr_engine import OCREngine, OCRResult
from .quality import load_image, validate_region
from .sn_parse import strip_label_prefix


@dataclass
class SNExtractionResult:
    """SN 提取结果。

    status:
        - ok: 成功提取唯一候选。
        - empty: 区域内无文字。
        - ambiguous: 多个候选无法消歧。
        - error: 引擎报错或区域/图片非法。
    """

    predicted_sn: str = ""
    candidates: list[dict] = field(default_factory=list)
    status: str = "empty"
    raw_texts: list[str] = field(default_factory=list)
    error_type: str = ""
    error_message: str = ""

    def to_dict(self) -> dict:
        return {
            "predicted_sn": self.predicted_sn,
            "candidates": list(self.candidates),
            "status": self.status,
            "raw_texts": list(self.raw_texts),
            "error_type": self.error_type,
            "error_message": self.error_message,
        }


def extract_sn_from_region(
    engine: OCREngine,
    image: str | os.PathLike | Any,
    region: tuple[int, int, int, int] | None = None,
    min_score: float = 0.0,
) -> SNExtractionResult:
    """从指定区域提取 SN。

    参数:
        engine: OCR 引擎。
        image: 图片路径或 numpy 数组。
        region: (x, y, width, height) 区域坐标；None 表示整图识别。
            非 None 时必须是合法区域，否则返回 error 状态。
        min_score: 最低识别分数阈值，低于此值的候选被过滤。

    返回:
        SNExtractionResult。
    """
    # 统一读取图片（Pillow + EXIF + 中文路径），OCR 与质量分析使用同一读图逻辑
    if isinstance(image, (str, os.PathLike)):
        try:
            img = load_image(image)
        except ValueError as e:
            return SNExtractionResult(
                status="error",
                error_type="ValueError",
                error_message=str(e),
            )
    else:
        img = image

    if region is not None:
        # 公共校验：非法区域（非正宽高、越界、非整数）直接报错，不静默整图/截短
        try:
            x, y, w, h = validate_region(img, region)
        except ValueError as e:
            return SNExtractionResult(
                status="error",
                error_type="ValueError",
                error_message=str(e),
            )
        roi = img[y : y + h, x : x + w]
        if roi.size == 0:
            return SNExtractionResult(
                status="error",
                error_type="ValueError",
                error_message="裁剪后区域为空",
            )
        ocr_result: OCRResult = engine.predict(roi)
    else:
        ocr_result = engine.predict(img)

    if ocr_result.status == "error":
        return SNExtractionResult(
            status="error",
            error_type=ocr_result.error_type,
            error_message=ocr_result.error_message,
        )

    # 过滤低分候选
    candidates = [
        d.to_dict()
        for d in ocr_result.detections
        if d.score >= min_score and d.text.strip()
    ]

    if not candidates:
        return SNExtractionResult(
            status="empty",
            raw_texts=ocr_result.raw_texts,
        )

    # 去重（保留原始文本）
    texts = [c["text"].strip() for c in candidates]
    unique_texts = list(dict.fromkeys(texts))  # 保序去重

    if len(unique_texts) == 1:
        stripped, _ = strip_label_prefix(unique_texts[0])
        return SNExtractionResult(
            predicted_sn=stripped,
            candidates=candidates,
            status="ok",
            raw_texts=ocr_result.raw_texts,
        )

    # 多个不同候选，无法消歧
    return SNExtractionResult(
        candidates=candidates,
        status="ambiguous",
        raw_texts=ocr_result.raw_texts,
    )
