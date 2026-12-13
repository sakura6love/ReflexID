"""视证通 · ReflexID 产品后端（A 方案：移动端 H5 + 云上后端）。

页面：
    GET /                     五页面前端（采集 / 清单 / 拍摄 / 核验 / 报告）
接口：
    GET  /api/health          存活
    GET  /api/ready           模型是否可推理
    GET  /api/templates       规则模板
    POST /api/tasks           建任务（按模板生成采集清单）
    GET  /api/tasks           任务列表
    GET  /api/tasks/{id}      任务详情
    POST /api/tasks/{id}/captures   上传一张取证照片并识别
    POST /api/scan/frame      实时引导：扫一帧，返回候选与建议
    POST /api/tasks/{id}/decide     规则核验
    GET  /api/tasks/{id}/report     核验报告
    GET  /api/tasks/{id}/export     导出证据包（JSON）
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import auth, db, session_cache
from .analyzer import candidates_from_detections, interpret
from .asset_version import DEFAULT_VERSION, inject_asset_version, resolve_deploy_version
from .decide import decide, persist
from .imaging import (
    ImageRejected,
    decode,
    make_thumb,
    quality_metrics,
    quality_verdict,
    save_image,
)
from .rules import TEMPLATES, get_template
from .scanner import DET_MODEL, REC_MODEL, engine_ready, ocr_once, recognize, scan_frame, warmup

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = Path(os.environ.get("REFLEXID_DATA_DIR", str(BASE_DIR.parent.parent / "data")))
UPLOAD_DIR = DATA_DIR / "uploads"
THUMB_DIR = DATA_DIR / "thumbs"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
THUMB_DIR.mkdir(parents=True, exist_ok=True)

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
SCAN_MAX_SIDE = 900
UI_VERSION = DEFAULT_VERSION


def _deploy_version() -> str:
    """当前部署版本：环境变量 REFLEXID_DEPLOY_VERSION 优先，回退内置常量。"""
    return resolve_deploy_version(os.environ)


_scan_lock = asyncio.Lock()

# 最近一次真实推理耗时（缓存命中不更新，避免伪造）
_last_infer_ms: int | None = None
_last_infer_at: str | None = None

PREPROCESS_VERSION = os.environ.get("REFLEXID_PREPROCESS_VERSION", "v1")


def roi_token(region_tuple) -> str:
    """ROI 归一化令牌：空→full，否则 x_y_w_h。"""
    if not region_tuple:
        return "full"
    x, y, w, h = region_tuple
    return f"{x}_{y}_{w}_{h}"


@asynccontextmanager
async def lifespan(app: FastAPI):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    db.get_engine()
    db.ensure_schema()
    auth.seed_default_users()
    if os.environ.get("REFLEXID_EAGER_LOAD", "0") == "1":
        try:
            await run_in_threadpool(warmup)
        except Exception as exc:  # noqa: BLE001 - 预热失败不应阻止服务启动
            print(f"[warn] OCR warmup failed: {exc}")
    yield


app = FastAPI(title="视证通 ReflexID", version=_deploy_version(), lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
# 原图/缩略图不再公开静态挂载：改由受控接口按身份与任务归属校验后返回文件


def _capture_media_url(task_id: str, capture_id: str, kind: str = "orig") -> str:
    """受控原图/缩略图 URL（经身份与任务归属校验后由后端返回文件）。"""
    return f"/api/tasks/{task_id}/captures/{capture_id}/image?kind={kind}"


@app.get("/")
def index():
    page = STATIC_DIR / "index.html"
    if not page.exists():
        raise HTTPException(status_code=500, detail="前端资源缺失")
    html = page.read_text(encoding="utf-8")
    # 为 CSS/JS 引用注入部署版本参数，破除手机端旧缓存；与 /api/health.version 同源。
    return HTMLResponse(inject_asset_version(html, _deploy_version()))


@app.get("/api/health")
def health():
    return {"status": "alive", "version": _deploy_version(), "time": db.now_iso()}


@app.get("/api/ready")
def ready():
    loaded = engine_ready()
    return JSONResponse(
        status_code=200 if loaded else 503,
        content={"status": "ready" if loaded else "not_ready", "model_loaded": loaded,
                 "models": {"det": DET_MODEL, "rec": REC_MODEL}},
    )


# --------------------------------------------------------------- 鉴权辅助 / 账号 / 受控资源

def _require_task_access(connection, task_id: str, user: dict) -> dict:
    """任务存在性 + 归属校验：管理员任意访问，普通用户仅本人任务。"""
    task = db.get_task(connection, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if user["role"] != "admin" and task.get("owner_id", "") != user["id"]:
        raise HTTPException(status_code=403, detail="无权访问该任务")
    return task


@app.post("/api/auth/login")
def auth_login(payload: dict):
    username = ((payload or {}).get("username") or "").strip()
    password = (payload or {}).get("password") or ""
    with db.conn() as connection:
        result = auth.login(connection, username, password)
    if not result:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    response = JSONResponse({"user": result["user"], "expires_at": result["expires_at"]})
    response.set_cookie(
        auth.SESSION_COOKIE, result["token"], max_age=auth.session_ttl_seconds(),
        httponly=True, samesite="lax", secure=auth.cookie_secure(),
    )
    return response


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    token = request.cookies.get(auth.SESSION_COOKIE)
    if token:
        with db.conn() as connection:
            db.delete_session(connection, token)
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.SESSION_COOKIE)
    return response


@app.get("/api/auth/me")
def auth_me(user: dict = Depends(auth.get_current_user)):
    return {"user": user}


@app.get("/api/tasks/{task_id}/captures/{capture_id}/image")
def capture_image(task_id: str, capture_id: str, kind: str = "orig",
                  user: dict = Depends(auth.get_current_user)):
    """受控原图/缩略图：校验身份与任务归属后返回文件（替代原公开 /media 静态目录）。"""
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        row = connection.execute(
            db.select(db.captures).where(
                (db.captures.c.id == capture_id) & (db.captures.c.task_id == task_id)
            )
        ).first()
        if not row:
            raise HTTPException(status_code=404, detail="图片不存在")
        capture = db.row_to_dict(row)
    path = capture["thumb_path"] if (kind == "thumb" and capture.get("thumb_path")) else capture["image_path"]
    file_path = Path(path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="图片文件缺失")
    return FileResponse(file_path)


@app.get("/api/admin/diagnostics")
def admin_diagnostics(user: dict = Depends(auth.require_admin)):
    """云服务状态诊断（仅管理员）。全部真实运行数据，脱敏：不含密码/完整连接串。"""
    diagnostics: dict = {"deploy_version": _deploy_version()}
    try:
        engine = db.get_engine()
        with db.conn() as connection:
            db.count_tasks(connection)
        diagnostics["db_backend"] = engine.dialect.name
        diagnostics["db_connected"] = True
        diagnostics["db"] = {"backend": engine.dialect.name, "connected": True}
    except Exception as exc:  # noqa: BLE001
        diagnostics["db_backend"] = None
        diagnostics["db_connected"] = False
        diagnostics["db"] = {"backend": None, "connected": False, "error": type(exc).__name__}
    redis_configured = bool((os.environ.get("REDIS_URL") or "").strip())
    try:
        cache = session_cache.get_cache()
        cache.set("rx:diag", "1", 30)
        ok = cache.get("rx:diag") == "1"
        backend = cache.backend()
        diagnostics["cache"] = {"backend": backend, "connected": bool(ok)}
        diagnostics["redis_status"] = {"backend": backend, "connected": bool(ok and backend == "redis")}
    except Exception as exc:  # noqa: BLE001
        diagnostics["cache"] = {"backend": None, "connected": False, "error": type(exc).__name__}
        diagnostics["redis_status"] = {"backend": None, "connected": False, "error": type(exc).__name__}
    diagnostics["redis_configured"] = redis_configured
    try:
        stats = session_cache.cache_stats()
        diagnostics["cache_hits"] = int(stats.get("hits", 0))
        diagnostics["cache_misses"] = int(stats.get("misses", 0))
    except Exception:  # noqa: BLE001
        diagnostics["cache_hits"] = 0
        diagnostics["cache_misses"] = 0
    diagnostics["ocr"] = {"det": DET_MODEL, "rec": REC_MODEL}
    diagnostics["last_infer_ms"] = _last_infer_ms
    diagnostics["last_infer_at"] = _last_infer_at
    return diagnostics


@app.get("/api/templates")
def templates(user: dict = Depends(auth.get_current_user)):
    return {"templates": TEMPLATES}


@app.post("/api/tasks")
async def create_task(payload: dict, user: dict = Depends(auth.get_current_user)):
    key = (payload or {}).get("template_key", "")
    template = get_template(key)
    if not template:
        raise HTTPException(status_code=400, detail="未知的规则模板")

    task_id = db.new_id("t")
    stamp = db.now_iso()
    with db.conn() as connection:
        connection.execute(
            db.tasks.insert().values(
                id=task_id,
                template_key=template["key"],
                template_name=template["name"],
                device_model=(payload.get("device_model") or "")[:120],
                delivery_type=template.get("delivery", ""),
                region_rule=template.get("region", ""),
                status="collecting",
                note=(payload.get("note") or "")[:500],
                owner_id=user["id"],
                created_at=stamp,
                updated_at=stamp,
            )
        )
        for item in template["items"]:
            connection.execute(
                db.task_items.insert().values(
                    task_id=task_id,
                    item_key=item["key"],
                    label=item["label"],
                    hint=item.get("hint", ""),
                    kind=item["kind"],
                    required=int(item.get("required", 1)),
                    seq=item.get("seq", 0),
                    state="pending",
                )
            )
        db.audit(connection, task_id, "create", {"template": template["key"]})
    return {"task_id": task_id}


def _task_bundle(connection, task_id: str) -> dict:
    task = db.get_task(connection, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    items = db.list_items(connection, task_id)
    captures = db.list_captures(connection, task_id)
    results = db.list_results(connection, task_id)
    decision = db.latest_decision(connection, task_id)
    if decision:
        # 决策表只存状态/检查项/原因；headline 与计数在读取时按检查项重算，
        # 保证老任务也能显示完整结论（而不是"通过 0 · 待补 0 · 失败 0"）。
        checks = decision.get("checks") or []
        decision["summary"] = {
            "pass": sum(1 for c in checks if c.get("status") == "pass"),
            "warn": sum(1 for c in checks if c.get("status") == "warn"),
            "fail": sum(1 for c in checks if c.get("status") == "fail"),
        }
        if not decision.get("headline"):
            decision["headline"] = {
                "pass": "材料齐全，标识一致，可提交官方核验",
                "fail": "两侧标识不一致，请勿提交",
            }.get(decision.get("status"), "还需补齐材料或重拍，当前不建议提交")

    results_by_capture = {r["capture_id"]: r for r in results}
    for cap in captures:
        cap["image_url"] = _capture_media_url(task_id, cap["id"], "orig")
        cap["thumb_url"] = _capture_media_url(task_id, cap["id"], "thumb")
        cap["result"] = results_by_capture.get(cap["id"])

    template = get_template(task["template_key"]) or {}
    done = 0
    total = 0
    for item in items:
        if item["required"]:
            total += 1
            if any(c["item_key"] == item["item_key"] for c in captures):
                done += 1

    return {
        "task": task,
        "template": template,
        "items": items,
        "captures": captures,
        "results": results,
        "decision": decision,
        "progress": {"done": done, "total": total},
    }


@app.get("/api/tasks")
def list_tasks(user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        query = db.select(db.tasks).order_by(db.tasks.c.created_at.desc())
        if user["role"] != "admin":
            # 普通用户仅见本人任务；历史无主任务(owner_id='')不对任何普通用户可见
            query = query.where(db.tasks.c.owner_id == user["id"])
        rows = connection.execute(query.limit(50)).all()
        out = []
        for row in rows:
            task = db.row_to_dict(row)
            items = db.list_items(connection, task["id"])
            caps = db.list_captures(connection, task["id"])
            latest = db.latest_decision(connection, task["id"])
            task["required_total"] = sum(1 for i in items if i["required"])
            task["captured"] = len({c["item_key"] for c in caps})
            task["decision_status"] = (latest or {}).get("status", "")
            out.append(task)
        return {"tasks": out}


@app.get("/api/tasks/{task_id}")
def task_detail(task_id: str, user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        return _task_bundle(connection, task_id)


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str, user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        connection.execute(db.captures.delete().where(db.captures.c.task_id == task_id))
        connection.execute(db.results.delete().where(db.results.c.task_id == task_id))
        connection.execute(db.decisions.delete().where(db.decisions.c.task_id == task_id))
        connection.execute(db.task_items.delete().where(db.task_items.c.task_id == task_id))
        connection.execute(db.tasks.delete().where(db.tasks.c.id == task_id))
    return {"deleted": task_id}


@app.post("/api/tasks/{task_id}/captures")
async def upload_capture(
    request: Request,
    task_id: str,
    item_key: str = Form(...),
    mode: str = Form("single"),
    region: str = Form(""),
    file: UploadFile = File(...),
    user: dict = Depends(auth.get_current_user),
):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if not data:
        raise HTTPException(status_code=400, detail="上传内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片超过 12 MB")

    try:
        img = await run_in_threadpool(decode, data)
    except ImageRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    with db.conn() as connection:
        task = db.get_task(connection, task_id)
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if user["role"] != "admin" and task.get("owner_id", "") != user["id"]:
            raise HTTPException(status_code=403, detail="无权访问该任务")
        items = db.list_items(connection, task_id)
        item = next((i for i in items if i["item_key"] == item_key), None)
        if item is None:
            raise HTTPException(status_code=400, detail="该任务没有这个采集项")

    capture_id = db.new_id("c")
    stamp = db.now_iso()
    task_dir = UPLOAD_DIR / task_id
    image_path = task_dir / f"{capture_id}.jpg"
    thumb_path = THUMB_DIR / task_id / f"{capture_id}.jpg"
    # 取消一致性（best-effort）：先落到临时目录，识别与写库前确认客户端仍在线再提交。
    tmp_dir = UPLOAD_DIR.parent / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_image = tmp_dir / f"{capture_id}.jpg"
    tmp_thumb = tmp_dir / f"{capture_id}.thumb.jpg"
    await run_in_threadpool(save_image, img, tmp_image, 92)
    await run_in_threadpool(save_image, make_thumb(img), tmp_thumb, 82)

    # 模式由服务端依采集项类型决定，不信任客户端传值
    server_mode = "coframe" if item["kind"] == "coframe" else "single"

    region_tuple = None
    if region.strip():
        try:
            parts = [int(float(v)) for v in region.split(",")]
            if len(parts) == 4:
                region_tuple = (parts[0], parts[1], parts[2], parts[3])
        except ValueError:
            region_tuple = None

    started = time.time()
    orientations = (0, 90, 180, 270) if server_mode == "single" else (0,)
    img_hash = hashlib.sha256(data).hexdigest()
    model_version = f"{DET_MODEL}+{REC_MODEL}"
    # 8 维隔离：user+task+item+mode+roi+preprocess_version+model_version+img_hash
    mode_token = server_mode
    roi_token_val = roi_token(region_tuple)
    preprocess_version = PREPROCESS_VERSION
    done_key = session_cache.dedupe_key(
        user["id"], task_id, item_key, mode_token, roi_token_val, preprocess_version, model_version, img_hash
    )
    # 重复提交控制：同用户/任务/图片/模型在短期 TTL 内重复提交直接拒绝（取消/丢弃不落标记）
    try:
        if session_cache.get_cache().get(done_key):
            return JSONResponse(status_code=409, content={
                "status": "duplicate", "detail": "该图片已提交过，请勿重复提交",
            })
    except Exception:  # noqa: BLE001 - 缓存不可用时不阻断正常上传
        pass
    # 短期结果缓存：同用户/任务/图片/模型在 TTL 内复用识别结果，避免重复推理
    cache_key = session_cache.ocr_key(
        user["id"], task_id, item_key, mode_token, roi_token_val, preprocess_version, model_version, img_hash
    )
    result = None
    try:
        result = session_cache.cache_get(cache_key)
    except Exception:  # noqa: BLE001
        result = None
    if not isinstance(result, dict):
        result = await run_in_threadpool(recognize, img, region_tuple, orientations, server_mode)
        # 真实推理后记录最近一次耗时（缓存命中分支不更新，避免伪造）
        global _last_infer_ms, _last_infer_at
        _last_infer_ms = int(result.get("elapsed_ms", 0))
        _last_infer_at = db.now_iso()
        try:
            session_cache.cache_set(cache_key, result, ttl=300)
        except Exception:  # noqa: BLE001 - 缓存失败不影响持久化
            pass
    overall_metrics = await run_in_threadpool(quality_metrics, img)
    overall_verdict = quality_verdict(overall_metrics)
    # 质量优先针对目标 SN 区域：有区域时用区域质量作为主判定
    region_quality = None
    if region_tuple:
        rx, ry, rw, rh = region_tuple
        crop = img[ry : ry + rh, rx : rx + rw]
        rm = await run_in_threadpool(quality_metrics, crop)
        region_quality = {"metrics": rm, "verdict": quality_verdict(rm)}
    primary = region_quality or {"metrics": overall_metrics, "verdict": overall_verdict}
    facts = result.get("facts", {})

    quality = {
        "metrics": primary["metrics"],
        "verdict": primary["verdict"],
        "overall": {"metrics": overall_metrics, "verdict": overall_verdict},
        "region": region_quality,
        "facts": facts,
        "orientation": result.get("orientation", 0),
        "coframe": {
            "both_found": bool(facts.get("both_found")),
            "found": facts.get("found", []),
            "coframe_candidates": facts.get("coframe_candidates"),
        },
    }

    # 提交前断连检查：用户取消（客户端已断开）则丢弃临时文件，不写库、不改任务状态。
    if await request.is_disconnected():
        for _tmp in (tmp_image, tmp_thumb):
            try:
                _tmp.unlink()
            except FileNotFoundError:
                pass
        return JSONResponse(
            status_code=499,
            content={"status": "discarded", "capture_id": capture_id},
        )

    # 客户端仍在等待：把临时文件落定到正式目录，再入库。
    image_path.parent.mkdir(parents=True, exist_ok=True)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_image.replace(image_path)
    tmp_thumb.replace(thumb_path)

    with db.conn() as connection:
        connection.execute(
            db.captures.insert().values(
                id=capture_id,
                task_id=task_id,
                item_key=item_key,
                mode=server_mode,
                image_path=str(image_path),
                thumb_path=str(thumb_path),
                width=int(img.shape[1]),
                height=int(img.shape[0]),
                quality=db.jdump(quality),
                created_at=stamp,
            )
        )
        connection.execute(
            db.results.insert().values(
                capture_id=capture_id,
                task_id=task_id,
                item_key=item_key,
                predicted_sn=result.get("predicted_sn", ""),
                candidates=db.jdump(result.get("candidates", [])),
                raw_texts=db.jdump(result.get("raw_texts", [])),
                status=result.get("status", "empty"),
                score=str(result.get("score", 0)),
                orientation=int(result.get("orientation", 0)),
                elapsed_ms=int(result.get("elapsed_ms", 0)),
                engine=f"{DET_MODEL}+{REC_MODEL}",
                created_at=stamp,
            )
        )
        state = "ok" if result.get("status") == "ok" else "warn"
        connection.execute(
            db.task_items.update()
            .where((db.task_items.c.task_id == task_id) & (db.task_items.c.item_key == item_key))
            .values(state=state)
        )
        connection.execute(
            db.tasks.update().where(db.tasks.c.id == task_id).values(updated_at=stamp)
        )
        # 补拍/新增照片后旧核验报告失效，下次报告按最新采集重新生成
        connection.execute(db.decisions.delete().where(db.decisions.c.task_id == task_id))
        db.audit(connection, task_id, "capture", {"item": item_key, "status": result.get("status")})

    try:
        session_cache.get_cache().set(done_key, "1", ttl=600)
        session_cache.put_capture_session(user["id"], task_id, item_key, {"state": "captured", "img_hash": img_hash})
    except Exception:  # noqa: BLE001 - 缓存标记失败不影响已持久化结果
        pass

    return {
        "capture_id": capture_id,
        "image_url": _capture_media_url(task_id, capture_id, "orig"),
        "thumb_url": _capture_media_url(task_id, capture_id, "thumb"),
        "quality": quality,
        "result": {
            "status": result.get("status"),
            "predicted_sn": result.get("predicted_sn", ""),
            "score": result.get("score", 0),
            "candidates": result.get("candidates", []),
            "raw_texts": result.get("raw_texts", []),
            "orientation": result.get("orientation", 0),
            # 是否读到「字面上像 SN」的候选：False 表示选中的方向也只是乱码，
            # 前端据此提示「换角度重拍」而不是把乱码当结果展示。
            "plausible": bool(result.get("plausible")),
            "tries": result.get("tries", []),
            "elapsed_ms": result.get("elapsed_ms", 0),
        },
        "elapsed_ms": int((time.time() - started) * 1000),
    }


@app.post("/api/scan/frame")
async def scan_live_frame(
    mode: str = Form("single"),
    session: str = Form(""),
    file: UploadFile = File(...),
    user: dict = Depends(auth.get_current_user),
):
    """实时引导：扫一帧。上一帧未完成时直接返回 busy，绝不排队。"""
    data = await file.read(3 * 1024 * 1024)
    await file.close()
    try:  # 采集会话心跳（短期缓存，失败不影响识别主流程）
        session_cache.cache_set(f"rx:scan:{session or 'default'}",
                                {"last_ts": time.time(), "mode": mode}, ttl=120)
    except Exception:  # noqa: BLE001
        pass
    if not data:
        raise HTTPException(status_code=400, detail="空帧")

    if _scan_lock.locked():
        return {"busy": True, "session": session}

    async with _scan_lock:
        try:
            img = await run_in_threadpool(decode, data)
        except ImageRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = await run_in_threadpool(scan_frame, img, mode, session)
        return {"busy": False, **result}


@app.post("/api/scan/ping")
async def scan_ping(payload: dict, user: dict = Depends(auth.get_current_user)):
    """前端把本地算出的质量指标发上来，这里只回确认与版本，便于记录引导链路。"""
    return {"ok": True, "ts": time.time(), "models": {"det": DET_MODEL, "rec": REC_MODEL}}


@app.post("/api/tasks/{task_id}/decide")
def decide_task(task_id: str, user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        bundle = _task_bundle(connection, task_id)
    decision = decide(bundle["task"], bundle["items"], bundle["captures"], bundle["results"])
    decision["id"] = persist(task_id, decision)
    return decision


@app.get("/api/tasks/{task_id}/report")
def task_report(task_id: str, user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        bundle = _task_bundle(connection, task_id)
        decision = bundle["decision"]
        if not decision:
            fresh = decide(bundle["task"], bundle["items"], bundle["captures"], bundle["results"])
            fresh["id"] = persist(task_id, fresh)
            decision = fresh
            bundle["decision"] = decision
        return {
            "task": bundle["task"],
            "template": bundle["template"],
            "items": bundle["items"],
            "captures": [
                {
                    "id": c["id"],
                    "item_key": c["item_key"],
                    "mode": c.get("mode"),
                    "image_url": c["image_url"],
                    "quality": c["quality"],
                    "result": c["result"],
                    "created_at": c["created_at"],
                }
                for c in bundle["captures"]
            ],
            "decision": decision,
            "disclaimer": "本结果只用于材料完整性与一致性预检，不代表官方核验结论。",
        }


@app.get("/api/tasks/{task_id}/export")
def export_task(task_id: str, user: dict = Depends(auth.get_current_user)):
    with db.conn() as connection:
        _require_task_access(connection, task_id, user)
        bundle = _task_bundle(connection, task_id)
        decision = bundle["decision"] or decide(
            bundle["task"], bundle["items"], bundle["captures"], bundle["results"]
        )
        payload = {
            "task": bundle["task"],
            "template": bundle["template"],
            "items": bundle["items"],
            "captures": [
                {
                    "id": c["id"],
                    "item_key": c["item_key"],
                    "mode": c["mode"],
                    "image_url": c["image_url"],
                    "quality": c["quality"],
                    "result": c["result"],
                }
                for c in bundle["captures"]
            ],
            "decision": decision,
            "generated_at": db.now_iso(),
            "engine": {"det": DET_MODEL, "rec": REC_MODEL},
        }
        db.audit(connection, task_id, "export", {})
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": f'attachment; filename="reflexid-{task_id}.json"'},
    )


@app.exception_handler(Exception)
async def unhandled(_request, exc: Exception):  # noqa: ANN001
    return JSONResponse(status_code=500, content={"detail": f"服务内部错误：{type(exc).__name__}"})
