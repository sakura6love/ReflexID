"""OCR 服务层：单实例、串行推理、按需方向搜索、实时帧丢弃。

设计取舍：
- 2 vCPU 上模型加载一次约 1-2 GB，必须单实例；推理用一把锁串行。
- 实时扫描用「最新帧覆盖」槽位：上一帧还没算完就丢弃新帧，永不排队，
  保证引导延迟不随拍摄时长增长。
- 方向搜索只在单张取证识别时启用（最多 4 次推理），实时扫描只跑 0°。
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

import cv2
import numpy as np

from ..ocr_engine import OCREngine

DET_MODEL = os.environ.get("REFLEXID_DET_MODEL", "PP-OCRv5_mobile_det")
REC_MODEL = os.environ.get("REFLEXID_REC_MODEL", "PP-OCRv5_mobile_rec")
# 送进 OCR 的长边上限。4G 上 900 左右是「速度×识别率」的平衡点：
# 720 很快但小字丢，1280 明显变慢；可用环境变量按机器能力覆盖。
_MAX_SIDE = int(os.environ.get("REFLEXID_OCR_MAX_SIDE", "1000"))
# 实时引导只求快，用更小的边长。
_LIVE_SIDE = int(os.environ.get("REFLEXID_LIVE_MAX_SIDE", "720"))

_engine: OCREngine | None = None
_engine_lock = threading.Lock()


def engine() -> OCREngine:
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = OCREngine(det_model=DET_MODEL, rec_model=REC_MODEL)
        return _engine


def engine_ready() -> bool:
    return _engine is not None and _engine.is_loaded


def warmup() -> None:
    eng = engine()
    if not eng.is_loaded:
        eng.load()


def _upscale_for_ocr(img: np.ndarray, max_side: int = 1600) -> np.ndarray:
    """把图裁到 OCR 合适的尺寸：大图降采样省时省内存，小图放大让字够大。

    4096×3072 的原始照片直接送进 server 模型会非常慢且吃内存；
    1600 长边在 4G 机器上能保持识别率同时把耗时压到秒级。
    """
    h, w = img.shape[:2]
    long_side = max(h, w)
    if long_side > max_side:
        scale = max_side / long_side
        return cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    if h >= 640 and w >= 640:
        return img
    scale = min(3.0, max(640 / max(h, 1), 640 / max(w, 1)))
    if scale <= 1.05:
        return img
    return cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def _rotate(img: np.ndarray, angle: int) -> np.ndarray:
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def ocr_once(img: np.ndarray, upscale: bool = True, max_side: int = 1600) -> dict:
    """单次 OCR（0°），返回 detections 与耗时。max_side 控制送进模型的长边。"""
    target = _upscale_for_ocr(img, max_side) if upscale else img
    started = time.time()
    result = engine().predict(target)
    elapsed = int((time.time() - started) * 1000)
    return {
        "status": result.status,
        "error": result.error_message,
        "detections": [d.to_dict() for d in result.detections],
        "elapsed_ms": elapsed,
        "scaled": target is not img,
        "scale": round(target.shape[1] / max(img.shape[1], 1), 3),
    }


def _serial_candidates(candidates: list[dict]) -> list[dict]:
    from .analyzer import plausible_sn

    return [
        candidate for candidate in candidates
        if plausible_sn(candidate["sn"]) and candidate["heuristic"] >= 0.5
        and candidate["ocr_score"] >= 0.6
    ]


def scan_frame(img: np.ndarray, mode: str = "single", frame_key: str = "") -> dict:
    """实时扫描一帧：只跑 0°，返回候选与解读。"""
    from .analyzer import candidates_from_detections, interpret

    started = time.time()
    res = ocr_once(img, upscale=True, max_side=_LIVE_SIDE)
    # 坐标是在放大后图上的，换算回原始帧
    scale = res["scale"] if res["scaled"] else 1.0
    dets = []
    for det in res["detections"]:
        det = dict(det)
        det["quad"] = [[p[0] / scale, p[1] / scale] for p in det.get("quad", [])]
        dets.append(det)

    h, w = img.shape[:2]
    cands = candidates_from_detections(dets, w, h)
    facts = interpret(_serial_candidates(cands), dets, mode, w, h)
    return {
        "status": res["status"],
        "error": res["error"],
        "detections": dets,
        "texts": [d["text"] for d in dets[:12]],
        "candidates": cands[:4],
        "facts": facts,
        "elapsed_ms": int((time.time() - started) * 1000),
        "frame_key": frame_key,
        "model": {"det": DET_MODEL, "rec": REC_MODEL},
    }


def recognize(
    img: np.ndarray,
    region: tuple[int, int, int, int] | None = None,
    orientations: tuple[int, ...] = (0,),
    mode: str = "single",
) -> dict:
    """单张取证识别：可指定裁剪区域，可做方向搜索。

    方向选择规则：优先 0°；若 0° 没有 SN 候选，才依次尝试 90/180/270，
    取候选启发式分最高者。规则不接触真值。
    """
    from .analyzer import candidates_from_detections, interpret

    h, w = img.shape[:2]
    offset = (0, 0)
    if region:
        x, y, rw, rh = region
        x, y = max(0, x), max(0, y)
        rw, rh = max(1, min(rw, w - x)), max(1, min(rh, h - y))
        img = img[y : y + rh, x : x + rw]
        offset = (x, y)

    tries: list[dict] = []
    chosen: dict | None = None
    for angle in orientations:
        rotated = _rotate(img, angle)
        res = ocr_once(rotated, upscale=True, max_side=_MAX_SIDE)
        scale = res["scale"] if res["scaled"] else 1.0
        dets = []
        for det in res["detections"]:
            det = dict(det)
            det["quad"] = [[p[0] / scale, p[1] / scale] for p in det.get("quad", [])]
            dets.append(det)
        rh, rw = rotated.shape[:2]
        cands = candidates_from_detections(dets, rw, rh)
        plausible = _serial_candidates(cands)
        entry = {
            "orientation": angle,
            "status": res["status"],
            "detections": dets,
            "candidates": cands,
            "plausible": plausible,
            "elapsed_ms": res["elapsed_ms"],
            "texts": [d["text"] for d in dets[:12]],
        }
        tries.append(entry)
        # 只有读到「字面上像 SN」的候选才停止搜索：有候选但全是乱码时，
        # 说明这个方向读错了，必须继续试其它方向。
        if plausible and plausible[0]["ocr_score"] >= 0.8:
            chosen = entry
            break

    if chosen is None:
        chosen = max((entry for entry in tries if entry["plausible"]),
                     key=lambda entry: entry["plausible"][0]["ocr_score"], default=None)
    if chosen is None:
        chosen = tries[0] if tries else {"orientation": 0, "detections": [], "candidates": [], "plausible": [], "status": "empty", "texts": []}

    facts = interpret(chosen["plausible"], chosen["detections"], mode, w, h)
    pool = chosen.get("plausible") or []
    best = pool[0] if pool else None
    return {
        "status": "review" if best and best["ocr_score"] < 0.8 else chosen.get("status", "empty"),
        "orientation": chosen["orientation"],
        "predicted_sn": best["sn"] if best else "",
        "score": best["ocr_score"] if best else 0.0,
        "plausible": bool(pool),
        "candidates": chosen["candidates"],
        "raw_texts": chosen.get("texts", []),
        "detections": chosen["detections"],
        "tries": [{"orientation": t["orientation"], "status": t["status"], "count": len(t["candidates"])} for t in tries],
        "elapsed_ms": sum(t["elapsed_ms"] for t in tries),
        "facts": facts,
        "region": list(region) if region else None,
        "offset": list(offset),
        "model": {"det": DET_MODEL, "rec": REC_MODEL},
    }


class LiveScanner:
    """最新帧优先的实时扫描器：不排队、不阻塞请求线程。"""

    def __init__(self) -> None:
        self._slot: dict | None = None
        self._lock = threading.Lock()
        self._busy = False
        self._last: dict | None = None
        self._thread: threading.Thread | None = None

    def submit(self, img: np.ndarray, mode: str, key: str) -> None:
        with self._lock:
            self._slot = {"img": img, "mode": mode, "key": key}
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._loop, daemon=True)
                self._thread.start()

    def _loop(self) -> None:
        while True:
            with self._lock:
                job = self._slot
                self._slot = None
                if job is None:
                    return
            try:
                result = scan_frame(job["img"], job["mode"], job["key"])
                with self._lock:
                    self._last = result
            except Exception as exc:  # noqa: BLE001 - 单帧失败不能让扫描线程退出
                with self._lock:
                    self._last = {"status": "error", "error": str(exc), "frame_key": job["key"]}

    def last(self) -> dict | None:
        with self._lock:
            return self._last

    def pending(self) -> bool:
        with self._lock:
            return self._slot is not None


scanner = LiveScanner()
