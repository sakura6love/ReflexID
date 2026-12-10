"""ReflexID 后端服务。

接口:
    GET  /health              服务存活
    GET  /ready               模型是否可推理
    POST /api/score-photo     图片质量分析
    POST /api/recognize-region  区域 OCR 识别
    POST /api/select-best     未实现（明确返回 501）

安全要点:
    - 上传使用随机临时目录，不用用户文件名拼接本地路径。
    - 异常路径也清理文件并关闭上传对象。
    - 在完整解码前用图片头尺寸检查像素上限；字节数超限返回 413。
    - 明确区分"未提供区域"与"提供了非法区域"：后者直接 400，绝不静默当整图。
    - CPU 推理不阻塞异步事件循环（run_in_executor）。
    - 单 OCR 实例推理串行 + 独立加载锁。
    - 成功与失败响应的错误消息均不包含临时绝对路径。
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from .ocr_engine import OCREngine, get_engine
from .quality import ImageTooLargeError, analyze_image, load_image, validate_region
from .sn_extractor import extract_sn_from_region

# 上传限制
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB
MAX_DECODE_PIXELS = 50_000_000  # 50 MP
MAX_FRAMES = 10
MAX_REGION_COORD = 100_000

# 允许的图片后缀（用于临时文件命名，避免 PaddleOCR 因未知后缀解码失败）
_ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
_CONTENT_TYPE_SUFFIX = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/bmp": ".bmp",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/tiff": ".tiff",
}


def _safe_suffix(filename: str | None, content_type: str | None) -> str:
    """从原始文件名或 content-type 推断安全扩展名，默认 .png。"""
    if filename:
        suffix = Path(filename).suffix.lower()
        if suffix in _ALLOWED_SUFFIXES:
            return suffix
    if content_type and content_type.lower() in _CONTENT_TYPE_SUFFIX:
        return _CONTENT_TYPE_SUFFIX[content_type.lower()]
    return ".png"


async def _save_upload(file: UploadFile, tmp_path: Path) -> None:
    """将上传内容写入临时文件，超过字节上限抛 413。"""
    total = 0
    with open(tmp_path, "wb") as buffer:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "上传文件过大")
            buffer.write(chunk)


# 全局 OCR 引擎（延迟加载）
_engine: OCREngine | None = None


def _get_engine() -> OCREngine:
    global _engine
    if _engine is None:
        _engine = get_engine()
    return _engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 不在启动时加载模型（避免阻塞启动）；首次请求时加载
    yield


app = FastAPI(title="ReflexID", lifespan=lifespan)


# ---------------------------------------------------------------------------
# 健康检查
# ---------------------------------------------------------------------------


@app.get("/health")
async def health():
    """服务存活检查。"""
    return {"status": "alive"}


@app.get("/ready")
async def ready():
    """模型是否可推理。"""
    engine = _get_engine()
    if engine.is_loaded:
        return {"status": "ready", "model_loaded": True}
    return JSONResponse(
        status_code=503,
        content={"status": "not_ready", "model_loaded": False},
    )


# ---------------------------------------------------------------------------
# 图片质量评分
# ---------------------------------------------------------------------------


@app.post("/api/score-photo")
async def score_photo_api(file: UploadFile = File(...)):
    """单张照片质量特征分析。"""
    tmp_dir = Path(tempfile.gettempdir()) / f"reflexid_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"upload{_safe_suffix(file.filename, file.content_type)}"

    try:
        await _save_upload(file, tmp_path)

        # 解码前由图片头尺寸检查像素上限；错误消息不含临时路径
        try:
            img = load_image(tmp_path, max_pixels=MAX_DECODE_PIXELS)
        except ImageTooLargeError as e:
            raise HTTPException(413, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, "图片解码失败或格式不支持") from e

        result = analyze_image(img)  # 传已解码数组，避免重复解码
        result["filename"] = file.filename
        return JSONResponse(result)

    finally:
        await file.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 区域 OCR 识别
# ---------------------------------------------------------------------------


@app.post("/api/recognize-region")
async def recognize_region_api(
    file: UploadFile = File(...),
    region_type: str = Form(...),
    x: int = Form(0),
    y: int = Form(0),
    width: int = Form(0),
    height: int = Form(0),
):
    """图片 + 区域类型 + 区域坐标，返回独立识别结果。

    区域语义:
        - 四个坐标全为 0：未提供区域，整图识别。
        - 否则视为提供了区域，必须完整合法（x,y>=0 且 width,height>0），
          非法直接 400，绝不静默改成整图。
    """
    if region_type not in ("engraved", "printed"):
        raise HTTPException(400, f"非法 region_type: {region_type}")

    for name, val in (("x", x), ("y", y), ("width", width), ("height", height)):
        if abs(val) > MAX_REGION_COORD:
            raise HTTPException(400, f"坐标 {name} 超限: {val}")

    # 区分"未提供区域"与"提供了非法区域"
    provided = not (x == 0 and y == 0 and width == 0 and height == 0)
    if provided:
        if x < 0 or y < 0 or width <= 0 or height <= 0:
            raise HTTPException(
                400,
                f"非法区域坐标: x={x}, y={y}, width={width}, height={height}",
            )
        region = (x, y, width, height)
    else:
        region = None

    tmp_dir = Path(tempfile.gettempdir()) / f"reflexid_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = tmp_dir / f"upload{_safe_suffix(file.filename, file.content_type)}"

    try:
        await _save_upload(file, tmp_path)

        # 解码前像素上限检查；错误消息不含临时路径
        try:
            img = load_image(tmp_path, max_pixels=MAX_DECODE_PIXELS)
        except ImageTooLargeError as e:
            raise HTTPException(413, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, "图片解码失败或格式不支持") from e

        if region is not None:
            try:
                validate_region(img, region)
            except ValueError as e:
                raise HTTPException(400, f"区域校验失败: {e}") from e

        engine = _get_engine()

        # CPU 推理放到线程池，不阻塞事件循环；传已解码数组避免重复读
        loop = asyncio.get_event_loop()
        sn_result = await loop.run_in_executor(
            None,
            lambda: extract_sn_from_region(engine, img, region),
        )

        result = sn_result.to_dict()
        result["region_type"] = region_type
        return JSONResponse(result)

    finally:
        await file.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# select-best: 明确未实现
# ---------------------------------------------------------------------------


@app.post("/api/select-best")
async def select_best_api():
    """多张照片选优：尚未实现，明确返回 501。"""
    raise HTTPException(501, "select-best 尚未实现")
