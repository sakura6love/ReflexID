"""PaddleOCR 3.x 适配器。

将 PaddleOCR 调用集中到一个适配器中，评测、接口和增强实验不得各自复制模型初始化。

设计要点：
- 延迟加载：导入模块不下载模型。create_engine() 显式构造引擎。
- 加载锁与推理锁分离：load() 有独立锁（double-checked），避免两个首次请求并发加载模型。
- 统一结果结构：OCRDetection（text, score, quad, branch, status）。
- 坐标使用 rec_polys（与 rec_texts/rec_scores 一一对应的识别框），不使用 dt_polys
  （检测框数量可能与过滤后的识别结果不一致，导致错配）。
- 严格校验 rec_texts / rec_scores / rec_polys 长度一致；缺字段时显式报结构错误，
  不静默补零分数或补空框。
- 正常无文字与引擎报错是不同状态（empty vs error）。
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from typing import Any

# 模型配置（初始候选，待真实图片验证后确定）
DEFAULT_DET_MODEL = "PP-OCRv5_server_det"
DEFAULT_REC_MODEL = "PP-OCRv5_server_rec"


@dataclass
class OCRDetection:
    """单条 OCR 检测结果（可 JSON 序列化）。"""

    text: str
    score: float
    quad: list[list[float]]  # 四边形坐标 [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]
    branch: str = "ocr"  # 处理分支标识

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "score": float(self.score),
            "quad": [[float(p) for p in pt] for pt in self.quad],
            "branch": self.branch,
        }


@dataclass
class OCRResult:
    """单张图片的 OCR 结果（可 JSON 序列化）。"""

    detections: list[OCRDetection] = field(default_factory=list)
    status: str = "ok"  # ok / empty / error
    error_type: str = ""
    error_message: str = ""
    raw_texts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "detections": [d.to_dict() for d in self.detections],
            "status": self.status,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "raw_texts": list(self.raw_texts),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


class OCREngine:
    """PaddleOCR 3.x 适配器，延迟加载，串行推理保护，加载锁保护。"""

    def __init__(
        self,
        device: str = "cpu",
        det_model: str = DEFAULT_DET_MODEL,
        rec_model: str = DEFAULT_REC_MODEL,
        use_doc_orientation_classify: bool = False,
        use_doc_unwarping: bool = False,
        use_textline_orientation: bool = False,
        enable_mkldnn: bool = False,
    ):
        self.device = device
        self.det_model = det_model
        self.rec_model = rec_model
        self.use_doc_orientation_classify = use_doc_orientation_classify
        self.use_doc_unwarping = use_doc_unwarping
        self.use_textline_orientation = use_textline_orientation
        self.enable_mkldnn = enable_mkldnn

        self._ocr: Any = None
        self._infer_lock = threading.Lock()  # 推理串行
        self._load_lock = threading.Lock()  # 加载串行（独立于推理锁）
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def load(self) -> None:
        """显式加载模型（联网下载）。重复调用安全，并发安全（double-checked locking）。"""
        if self._loaded:
            return
        with self._load_lock:
            if self._loaded:
                return
            from paddleocr import PaddleOCR

            self._ocr = PaddleOCR(
                device=self.device,
                text_detection_model_name=self.det_model,
                text_recognition_model_name=self.rec_model,
                use_doc_orientation_classify=self.use_doc_orientation_classify,
                use_doc_unwarping=self.use_doc_unwarping,
                use_textline_orientation=self.use_textline_orientation,
                enable_mkldnn=self.enable_mkldnn,
            )
            self._loaded = True

    def predict(self, image: str | os.PathLike | Any) -> OCRResult:
        """对单张图片执行 OCR。

        参数:
            image: 图片路径（str/Path）或 numpy 数组。

        返回:
            OCRResult。status 为 ok（有文字）/ empty（无文字）/ error（引擎或结构错误）。
        """
        if not self._loaded:
            self.load()

        # PaddleOCR 只接受 numpy.ndarray 或 str，PathLike 需转为 str
        if isinstance(image, os.PathLike):
            image = str(image)

        with self._infer_lock:
            try:
                raw = self._ocr.predict(image)
                return self._parse_result(raw)
            except Exception as e:  # noqa: BLE001 - 引擎/结构错误统一转为 error 状态
                return OCRResult(
                    status="error",
                    error_type=type(e).__name__,
                    error_message=str(e),
                )

    @staticmethod
    def _get_res(item: Any) -> dict:
        """从 predict() 结果元素提取含 rec_texts 等字段的 res 字典。

        PaddleOCR 3.8.0 的 OCRResult 是 dict 子类，字段在 item['res'] 内。
        """
        if isinstance(item, dict):
            res = item.get("res")
            if isinstance(res, dict):
                return res
            return item
        json_attr = getattr(item, "json", None)
        if isinstance(json_attr, dict):
            res = json_attr.get("res")
            if isinstance(res, dict):
                return res
        raise ValueError("无法解析 OCR 结果结构（缺少 res 字段）")

    def _parse_result(self, raw: Any) -> OCRResult:
        """解析 PaddleOCR 3.x predict() 结果为统一结构。

        使用 rec_texts / rec_scores / rec_polys 三字段，严格校验长度一致。
        缺字段或长度不一致时显式抛结构错误（由 predict 转为 error 状态）。
        """
        detections: list[OCRDetection] = []
        raw_texts: list[str] = []

        items = list(raw) if raw is not None else []

        for item in items:
            res = self._get_res(item)
            rec_texts = res.get("rec_texts")
            rec_scores = res.get("rec_scores")
            rec_polys = res.get("rec_polys")

            if rec_texts is None:
                raise ValueError("OCR 结果缺少 rec_texts 字段，PaddleOCR 版本可能不兼容")

            n = len(rec_texts)
            if rec_scores is None or len(rec_scores) != n:
                got = 0 if rec_scores is None else len(rec_scores)
                raise ValueError(
                    f"OCR 结果结构错误: rec_scores 数量({got}) 与 rec_texts 数量({n}) 不一致"
                )
            if rec_polys is None or len(rec_polys) != n:
                got = 0 if rec_polys is None else len(rec_polys)
                raise ValueError(
                    f"OCR 结果结构错误: rec_polys 数量({got}) 与 rec_texts 数量({n}) 不一致"
                )

            for text, score, poly in zip(rec_texts, rec_scores, rec_polys):
                detections.append(
                    OCRDetection(
                        text=str(text),
                        score=float(score),
                        quad=self._normalize_quad(poly),
                        branch="ocr",
                    )
                )
                raw_texts.append(str(text))

        status = "ok" if detections else "empty"
        return OCRResult(detections=detections, status=status, raw_texts=raw_texts)

    @staticmethod
    def _normalize_quad(poly: Any) -> list[list[float]]:
        """将多边形坐标规范化为 [[x,y],...] 浮点列表。"""
        if poly is None:
            return []
        try:
            return [[float(p) for p in pt] for pt in poly]
        except (TypeError, ValueError):
            return []

    def model_info(self) -> dict:
        """返回模型配置信息。"""
        return {
            "device": self.device,
            "det_model": self.det_model,
            "rec_model": self.rec_model,
            "use_doc_orientation_classify": self.use_doc_orientation_classify,
            "use_doc_unwarping": self.use_doc_unwarping,
            "use_textline_orientation": self.use_textline_orientation,
            "enable_mkldnn": self.enable_mkldnn,
            "loaded": self._loaded,
        }


# ---------------------------------------------------------------------------
# 模块级单例（延迟加载，导入不触发模型下载）
# ---------------------------------------------------------------------------

_default_engine: OCREngine | None = None
_default_lock = threading.Lock()


def get_engine() -> OCREngine:
    """获取模块级默认 OCR 引擎单例（延迟加载）。"""
    global _default_engine
    with _default_lock:
        if _default_engine is None:
            _default_engine = OCREngine()
    return _default_engine
