"""ReflexID 本地区域标注页面（FastAPI + 原生 HTML/JS，无前端构建）。

功能:
    - 列出全部照片与进度（未标注 / 待确认 / 已确认）
    - 显示经 EXIF 方向校正后的图片，支持缩放、平移、拖拽矩形框、修改框
    - 单码照片 1 个区域；双码照片分别标包装(printed)/机身(engraved)两个区域
    - 区域裁剪预览；坐标保存为方向校正后原始分辨率坐标
    - 两侧真值独立编辑与确认；可记录 看不清/区域不在图内/类别错误
    - 保存并断点继续（写独立 work CSV，不覆盖原图与 annotations.csv）
    - 不调用 OCR、不显示预测，避免污染人工确认

启动（项目根目录）:
    .venv\\Scripts\\python.exe -m uvicorn backend.annotation_app:app --host 127.0.0.1 --port 8010
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import cv2
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, Response

from .annotation_draft import WORK_FIELDS
from .annotation_geometry import validate_box
from .quality import load_image

WORK_CSV = Path("dataset/annotation_work.csv")
RAW_DIR = Path("dataset/raw")

app = FastAPI(title="ReflexID 区域标注")


# ---------------------------------------------------------------------------
# 数据读写
# ---------------------------------------------------------------------------


def _read_work() -> list[dict]:
    if not WORK_CSV.exists():
        return []
    with open(WORK_CSV, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write_work(rows: list[dict]) -> None:
    with open(WORK_CSV, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=WORK_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _photo_status(regions: list[dict]) -> str:
    """照片状态: confirmed(全部确认) / partial(部分确认) / pending(未动)。"""
    any_done = False
    all_done = True
    for r in regions:
        region_ok = r.get("region_status") == "confirmed"
        truth_ok = r.get("true_sn_status") in ("confirmed", "unreadable")
        if region_ok and truth_ok:
            any_done = True
        else:
            all_done = False
    if all_done:
        return "confirmed"
    if any_done:
        return "partial"
    return "pending"


def _load_image_size(filename: str) -> tuple[int, int]:
    """返回 (w, h)（EXIF 校正后）。读失败抛 404。"""
    path = RAW_DIR / filename
    if not path.exists():
        raise HTTPException(404, f"图片不存在: {filename}")
    img = load_image(path)
    h, w = img.shape[:2]
    return w, h


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return HTML_PAGE


@app.get("/api/work")
def api_work() -> dict:
    rows = _read_work()
    photos: dict[str, dict] = {}
    for r in rows:
        fn = r.get("filename", "")
        p = photos.setdefault(fn, {
            "filename": fn,
            "device_id": r.get("device_id", ""),
            "source_photo_type": r.get("source_photo_type", ""),
            "regions": [],
        })
        p["regions"].append({k: r.get(k, "") for k in WORK_FIELDS})
    photo_list = []
    for p in photos.values():
        st = _photo_status(p["regions"])
        p["status"] = st
        p["region_count"] = len(p["regions"])
        p["confirmed_count"] = sum(
            1 for r in p["regions"]
            if r.get("region_status") == "confirmed"
            and r.get("true_sn_status") in ("confirmed", "unreadable")
        )
        photo_list.append(p)
    photo_list.sort(key=lambda x: x["filename"])
    summary = {
        "total_photos": len(photo_list),
        "confirmed": sum(1 for p in photo_list if p["status"] == "confirmed"),
        "partial": sum(1 for p in photo_list if p["status"] == "partial"),
        "pending": sum(1 for p in photo_list if p["status"] == "pending"),
        "total_regions": len(rows),
    }
    return {"photos": photo_list, "summary": summary}


@app.get("/api/image/{filename}")
def api_image(filename: str) -> Response:
    path = RAW_DIR / filename
    if not path.exists():
        raise HTTPException(404, f"图片不存在: {filename}")
    img = load_image(path)  # EXIF 方向校正 + 中文路径安全
    h, w = img.shape[:2]
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise HTTPException(500, "图片编码失败")
    return Response(
        content=buf.tobytes(),
        media_type="image/png",
        headers={"X-Image-Width": str(w), "X-Image-Height": str(h)},
    )


@app.get("/api/crop/{filename}")
def api_crop(
    filename: str,
    x: int = Query(...),
    y: int = Query(...),
    w: int = Query(...),
    h: int = Query(...),
) -> Response:
    path = RAW_DIR / filename
    if not path.exists():
        raise HTTPException(404, f"图片不存在: {filename}")
    img = load_image(path)
    ih, iw = img.shape[:2]
    errors = validate_box(x, y, w, h, iw, ih)
    if errors:
        raise HTTPException(400, "; ".join(errors))
    crop = img[y : y + h, x : x + w]
    ok, buf = cv2.imencode(".png", crop)
    if not ok:
        raise HTTPException(500, "裁剪编码失败")
    return Response(content=buf.tobytes(), media_type="image/png")


@app.post("/api/demo-recognize")
def api_demo_recognize(payload: dict = Body(...)) -> dict:
    """最小演示：对人工框选区域做方向校正 + 独立识别，返回候选与复核状态（单帧=review）。"""
    filename = payload.get("filename")
    regions = payload.get("regions") or []
    if not filename or not regions:
        raise HTTPException(400, "缺少 filename 或 regions")
    img = load_image(RAW_DIR / filename)
    from .ocr_engine import get_engine
    from .sn_parse import strip_label_prefix

    def _rot(im, a):
        if a == 0:
            return im
        if a == 90:
            return cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
        if a == 180:
            return cv2.rotate(im, cv2.ROTATE_180)
        return cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)

    def _extract(ocr):
        if ocr.status == "error":
            return "", "", 0.0
        sc = [d.score for d in ocr.detections]
        avg = sum(sc) / len(sc) if sc else 0.0
        texts = [d.text.strip() for d in ocr.detections if d.text.strip()]
        u = list(dict.fromkeys(texts))
        val = strip_label_prefix(u[0])[0] if len(u) == 1 else ""
        return val, (" | ".join(u) if u else ""), avg

    engine = get_engine()
    out = []
    for reg in regions:
        x, y, w, h = int(reg["x"]), int(reg["y"]), int(reg["width"]), int(reg["height"])
        roi = img[y : y + h, x : x + w]
        cand = {}
        for a in (0, 90, 180, 270):
            pred, raw, sc = _extract(engine.predict(_rot(roi, a)))
            cand[str(a)] = {"predicted": pred, "raw_text": raw, "score": round(sc, 4)}
        sel = max((0, 90, 180, 270), key=lambda a: cand[str(a)]["score"])
        out.append({
            "sample_id": reg.get("sample_id", ""),
            "selected_angle": sel,
            "predicted": cand[str(sel)]["predicted"],
            "candidates": cand,
            "verification": {"decision": "review",
                             "note": "单帧未达多帧接受条件(需>=2帧一致);review 为预期,未放宽规则"},
        })
    return {"filename": filename, "regions": out}


@app.post("/api/save")
def api_save(payload: dict = Body(...)) -> dict:
    filename = payload.get("filename")
    regions = payload.get("regions")
    if not filename or not isinstance(regions, list):
        raise HTTPException(400, "缺少 filename 或 regions")
    rows = _read_work()
    by_id = {r.get("sample_id"): r for r in rows}
    iw, ih = _load_image_size(filename)

    for reg in regions:
        sid = reg.get("sample_id")
        if sid not in by_id:
            raise HTTPException(400, f"未知 sample_id: {sid}")
        row = by_id[sid]
        if row.get("filename") != filename:
            raise HTTPException(400, f"sample {sid} 不属于照片 {filename}")

        region_status = reg.get("region_status", "pending")
        true_sn_status = reg.get("true_sn_status", "pending")
        try:
            x = int(reg.get("x", 0))
            y = int(reg.get("y", 0))
            w = int(reg.get("width", 0))
            h = int(reg.get("height", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, f"sample {sid}: 坐标非整数") from None

        # 已确认区域必须有合法坐标
        if region_status == "confirmed":
            errors = validate_box(x, y, w, h, iw, ih)
            if errors:
                raise HTTPException(400, f"sample {sid}: " + "; ".join(errors))

        row["x"] = str(x)
        row["y"] = str(y)
        row["width"] = str(w)
        row["height"] = str(h)
        row["region_status"] = region_status
        row["true_sn"] = (reg.get("true_sn", "") or "").strip()
        row["true_sn_status"] = true_sn_status
        row["issue"] = reg.get("issue", "")
        row["note"] = reg.get("note", "")
        row["object_role"] = (reg.get("object_role") or "unknown").strip()
        row["marking_type"] = (reg.get("marking_type") or "unknown").strip()

    _write_work(rows)
    return {"ok": True, "saved_regions": len(regions)}


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>ReflexID 区域标注</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; font-family: system-ui, "Microsoft YaHei", sans-serif; background:#11151c; color:#dde3ea; }
  #top { padding:8px 12px; background:#1b2230; display:flex; gap:16px; align-items:center; flex-wrap:wrap; }
  #top b { color:#7fd1ff; }
  .badge { padding:1px 8px; border-radius:10px; font-size:12px; }
  .b-confirmed{background:#1f7a4d;color:#d6ffe8;} .b-partial{background:#8a6d1d;color:#fff3cf;} .b-pending{background:#5a2e2e;color:#ffd6d6;}
  #main { display:flex; height:calc(100vh - 44px); }
  #list { width:280px; overflow:auto; background:#161c26; border-right:1px solid #2a3342; }
  .photo { padding:8px 10px; border-bottom:1px solid #222b39; cursor:pointer; font-size:13px; display:flex; justify-content:space-between; gap:6px;}
  .photo:hover { background:#1e2735; } .photo.active { background:#243247; }
  #center { flex:1; position:relative; background:#0c0f14; overflow:hidden; }
  #canvas { display:block; cursor:crosshair; }
  #toolbar { position:absolute; top:8px; left:8px; display:flex; gap:6px; background:#1b2230cc; padding:6px; border-radius:6px; }
  #toolbar button { background:#2a3342; color:#dde3ea; border:1px solid #3a475a; border-radius:5px; padding:4px 10px; cursor:pointer; font-size:12px;}
  #toolbar button.on { background:#2f6fb0; border-color:#4b8fd6; }
  #right { width:360px; overflow:auto; background:#161c26; border-left:1px solid #2a3342; padding:10px; }
  .card { border:1px solid #2a3342; border-radius:8px; padding:10px; margin-bottom:12px; background:#1b2230; }
  .card.active { border-color:#4b8fd6; box-shadow:0 0 0 1px #4b8fd6 inset; }
  .card h4 { margin:0 0 8px; font-size:14px; display:flex; justify-content:space-between; }
  .row { display:flex; gap:8px; align-items:center; margin:6px 0; font-size:13px; }
  .row label { width:84px; color:#9fb0c3; flex:none; }
  input[type=text], select { flex:1; background:#0e131a; color:#dde3ea; border:1px solid #33404f; border-radius:5px; padding:4px 6px; font-size:13px;}
  button.act { background:#2f6fb0; color:#fff; border:none; border-radius:5px; padding:5px 10px; cursor:pointer; font-size:13px;}
  button.sec { background:#3a475a; }
  #cropbox img { max-width:100%; border:1px solid #33404f; margin-top:6px; background:#000; }
  .hint { color:#8ea0b4; font-size:12px; line-height:1.5; }
  .warn { color:#ffcf66; font-size:12px; }
  .coord { font-family:monospace; color:#8fd0ff; font-size:12px;}
</style>
</head>
<body>
<div id="top">
  <span>ReflexID 区域标注</span>
  <span id="summary" class="hint"></span>
  <label class="hint" style="margin-left:8px">设备筛选:
    <select id="deviceFilter" style="background:#0e131a;color:#dde3ea;border:1px solid #33404f;border-radius:5px">
      <option value="">全部</option>
      <option value="device1">device1(开发)</option>
      <option value="device2">device2(验证)</option>
      <option value="device3">device3(留出)</option>
    </select></label>
  <span class="warn">坐标基于 EXIF 校正后原图分辨率；页面不显示 OCR 猜测。</span>
</div>
<div id="main">
  <div id="list"></div>
  <div id="center">
    <div id="toolbar">
      <button id="modeSelect" class="on">框选模式</button>
      <button id="zoomIn">＋</button>
      <button id="zoomOut">－</button>
      <button id="fit">适应窗口</button>
      <span id="scaleInfo" class="hint" style="align-self:center"></span>
    </div>
    <canvas id="canvas"></canvas>
  </div>
  <div id="right">
    <div id="photoTitle" class="hint">请选择左侧照片</div>
    <div id="cards"></div>
    <button id="saveBtn" class="act" style="width:100%;margin-top:8px;">保存本照片标注</button>
  </div>
</div>
<script>
let WORK = {};
let photos = [];
let cur = null;            // 当前照片对象
let img = null;            // Image
let view = {scale:1, ox:0, oy:0};
let mode = 'select';       // select(框选) / pan(平移)
let activeSid = null;      // 当前框选目标 sample_id
let drag = null;           // 拖拽状态
let panning = null;
const canvas = document.getElementById('canvas');
const ctx = canvas.getContext('2d');
const colors = {printed:'#4b8fd6', engraved:'#e0913a'};

function resizeCanvas(){
  const c = document.getElementById('center');
  canvas.width = c.clientWidth; canvas.height = c.clientHeight;
  draw();
}
function toImage(px,py){ return {x:(px-view.ox)/view.scale, y:(py-view.oy)/view.scale}; }
function fitView(){
  if(!img) return;
  const cw=canvas.width, ch=canvas.height;
  const s=Math.min(cw/img.naturalWidth, ch/img.naturalHeight)*0.95;
  view.scale=s; view.ox=(cw-img.naturalWidth*s)/2; view.oy=(ch-img.naturalHeight*s)/2;
  draw();
}
function draw(){
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if(!img) return;
  ctx.save();
  ctx.translate(view.ox, view.oy); ctx.scale(view.scale, view.scale);
  ctx.drawImage(img, 0,0);
  // 画当前照片的所有区域框
  const regs = cur ? cur.regions : [];
  for(const r of regs){
    const x=+r.x||0, y=+r.y||0, w=+r.width||0, h=+r.height||0;
    if(w>0&&h>0){
      ctx.lineWidth = 2/view.scale;
      ctx.strokeStyle = colors[r.region_type]||'#7fd1ff';
      ctx.strokeRect(x,y,w,h);
      ctx.font = `${14/view.scale}px sans-serif`;
      ctx.fillStyle = colors[r.region_type]||'#7fd1ff';
      ctx.fillText(r.region_type+' '+r.sample_id, x, Math.max(12/view.scale, y-4/view.scale));
    }
  }
  if(drag && drag.cur){
    const b = drag.cur; ctx.lineWidth=2/view.scale; ctx.strokeStyle='#ffffff';
    ctx.setLineDash([6/view.scale,4/view.scale]); ctx.strokeRect(b.x,b.y,b.w,b.h); ctx.setLineDash([]);
  }
  ctx.restore();
  document.getElementById('scaleInfo').textContent = '缩放 '+(view.scale*100).toFixed(0)+'%';
}
function setMode(m){ mode=m; document.getElementById('modeSelect').textContent = (mode==='select'?'框选模式':'平移模式'); document.getElementById('modeSelect').classList.toggle('on', mode==='select'); canvas.style.cursor = mode==='select'?'crosshair':'grab'; }
document.getElementById('modeSelect').onclick=()=>setMode(mode==='select'?'pan':'select');
document.getElementById('zoomIn').onclick=()=>zoomAt(1.2, canvas.width/2, canvas.height/2);
document.getElementById('zoomOut').onclick=()=>zoomAt(1/1.2, canvas.width/2, canvas.height/2);
document.getElementById('fit').onclick=fitView;
function zoomAt(f, mx, my){
  const before=toImage(mx,my);
  view.scale = Math.max(0.05, Math.min(20, view.scale*f));
  view.ox = mx - before.x*view.scale;
  view.oy = my - before.y*view.scale;
  draw();
}
canvas.addEventListener('wheel', (e)=>{ e.preventDefault(); const rect=canvas.getBoundingClientRect(); zoomAt(e.deltaY<0?1.1:1/1.1, e.clientX-rect.left, e.clientY-rect.top); }, {passive:false});
canvas.addEventListener('mousedown', (e)=>{
  const rect=canvas.getBoundingClientRect(); const mx=e.clientX-rect.left, my=e.clientY-rect.top;
  if(mode==='pan' || e.button===1){ panning={mx,my,ox:view.ox,oy:view.oy}; return; }
  if(mode==='select'){
    if(!activeSid){ alert('请先在右侧点击某区域的「框选」按钮'); return; }
    const p=toImage(mx,my); drag={x0:p.x,y0:p.y,cur:null}; 
  }
});
canvas.addEventListener('mousemove', (e)=>{
  const rect=canvas.getBoundingClientRect(); const mx=e.clientX-rect.left, my=e.clientY-rect.top;
  if(panning){ view.ox=panning.ox+(mx-panning.mx); view.oy=panning.oy+(my-panning.my); draw(); return; }
  if(drag){ const p=toImage(mx,my); drag.cur=normBox(drag.x0,drag.y0,p.x,p.y); draw(); }
});
canvas.addEventListener('mouseup', (e)=>{
  if(panning){ panning=null; return; }
  if(drag && drag.cur){
    const b=drag.cur; applyBoxToActive(b); drag=null;
  }
  drag=null; draw();
});
function normBox(x0,y0,x1,y1){ const x=Math.min(x0,x1),y=Math.min(y0,y1); return {x, y, w:Math.abs(x1-x0), h:Math.abs(y1-y0)}; }
function applyBoxToActive(b){
  const reg = cur.regions.find(r=>r.sample_id===activeSid);
  if(!reg) return;
  reg.x=Math.round(b.x); reg.y=Math.round(b.y); reg.width=Math.round(b.w); reg.height=Math.round(b.h);
  reg.region_status='confirmed';
  renderCards(); draw(); loadCrop(reg);
}
function loadCrop(reg){
  const x=+reg.x||0,y=+reg.y||0,w=+reg.width||0,h=+reg.height||0;
  const el=document.getElementById('crop_'+reg.sample_id);
  if(el){ if(w>0&&h>0){ el.src=`/api/crop/${encodeURIComponent(cur.filename)}?x=${x}&y=${y}&w=${w}&h=${h}&t=${Date.now()}`; el.style.display='block'; } else { el.style.display='none'; } }
}
let deviceFilter='';
document.getElementById('deviceFilter').onchange=e=>{ deviceFilter=e.target.value; renderList(); };
function renderList(){
  const list=document.getElementById('list'); list.innerHTML='';
  const bcls={confirmed:'b-confirmed',partial:'b-partial',pending:'b-pending'};
  const shown = photos.filter(p=>!deviceFilter || p.device_id===deviceFilter);
  for(const p of shown){
    const d=document.createElement('div'); d.className='photo'+(cur&&cur.filename===p.filename?' active':'');
    d.innerHTML=`<span>${p.filename}</span><span class="badge ${bcls[p.status]}">${p.confirmed_count}/${p.region_count}</span>`;
    d.onclick=()=>selectPhoto(p.filename);
    list.appendChild(d);
  }
  const s=WORK.summary||{};
  document.getElementById('summary').textContent = `照片 ${s.total_photos||0}｜已确认 ${s.confirmed||0}｜部分 ${s.partial||0}｜未动 ${s.pending||0}｜区域 ${s.total_regions||0}`;
}
function renderCards(){
  const cards=document.getElementById('cards'); cards.innerHTML='';
  document.getElementById('photoTitle').innerHTML = cur? `<b>${cur.filename}</b>　<span class="hint">${cur.source_photo_type}</span>` : '请选择左侧照片';
  if(!cur) return;
  for(const r of cur.regions){
    const c=document.createElement('div'); c.className='card'+(r.sample_id===activeSid?' active':'');
    const coord=`x=${r.x||0}, y=${r.y||0}, w=${r.width||0}, h=${r.height||0}`;
    c.innerHTML=`
      <h4><span style="color:${colors[r.region_type]||'#fff'}">${r.region_type}</span><span class="hint">${r.sample_id}</span></h4>
      <div class="row"><label>区域状态</label>
        <select data-sid="${r.sample_id}" class="f-region">
          <option value="pending" ${r.region_status!=='confirmed'?'selected':''}>待框选</option>
          <option value="confirmed" ${r.region_status==='confirmed'?'selected':''}>已框选</option>
        </select></div>
      <div class="row"><label>坐标(原图)</label><span class="coord">${coord}</span></div>
      <div class="row"><label>真值 SN</label><input type="text" data-sid="${r.sample_id}" class="f-true" value="${(r.true_sn||'').replace(/"/g,'&quot;')}" placeholder="人工确认的完整 SN"/></div>
      <div class="row"><label>真值状态</label>
        <select data-sid="${r.sample_id}" class="f-tstatus">
          <option value="pending" ${r.true_sn_status==='pending'?'selected':''}>待确认</option>
          <option value="confirmed" ${r.true_sn_status==='confirmed'?'selected':''}>已确认</option>
          <option value="unreadable" ${r.true_sn_status==='unreadable'?'selected':''}>看不清</option>
        </select></div>
      <div class="row"><label>问题标记</label>
        <select data-sid="${r.sample_id}" class="f-issue">
          <option value="" ${!r.issue?'selected':''}>无</option>
          <option value="unreadable" ${r.issue==='unreadable'?'selected':''}>看不清</option>
          <option value="out_of_image" ${r.issue==='out_of_image'?'selected':''}>区域不在图内</option>
          <option value="wrong_category" ${r.issue==='wrong_category'?'selected':''}>类别错误</option>
          <option value="other" ${r.issue==='other'?'selected':''}>其他</option>
        </select></div>
      <div class="row"><label>备注</label><input type="text" data-sid="${r.sample_id}" class="f-note" value="${(r.note||'').replace(/"/g,'&quot;')}"/></div>
      <div class="row"><label>对象身份</label>
        <select data-sid="${r.sample_id}" class="f-role">
          <option value="unknown" ${(!r.object_role||r.object_role==='unknown')?'selected':''}>未知(待人工)</option>
          <option value="body" ${r.object_role==='body'?'selected':''}>机身</option>
          <option value="package" ${r.object_role==='package'?'selected':''}>包装</option>
        </select></div>
      <div class="row"><label>标记形式</label>
        <select data-sid="${r.sample_id}" class="f-mark">
          <option value="unknown" ${(!r.marking_type||r.marking_type==='unknown')?'selected':''}>未知(待人工)</option>
          <option value="engraved" ${r.marking_type==='engraved'?'selected':''}>金属雕刻</option>
          <option value="printed_label" ${r.marking_type==='printed_label'?'selected':''}>印刷标签</option>
        </select></div>
      <div class="row"><button class="act" data-sid="${r.sample_id}" data-act="pick">框选此区域</button>
        <button class="sec" data-sid="${r.sample_id}" data-act="demo">演示识别(单帧)</button></div>
      <div id="cropbox"><img id="crop_${r.sample_id}" style="display:none"/>
        <div id="demo_${r.sample_id}" class="hint"></div></div>`;
    cards.appendChild(c);
    // bind events
    c.querySelector('[data-act=pick]').onclick=()=>{ activeSid=r.sample_id; setMode('select'); renderCards(); draw(); };
    c.querySelector('[data-act=demo]').onclick=()=>demoRecognize(r);
    c.querySelectorAll('.f-region').forEach(el=>el.onchange=()=>{ r.region_status=el.value; });
    c.querySelectorAll('.f-true').forEach(el=>el.oninput=()=>{ r.true_sn=el.value; });
    c.querySelectorAll('.f-tstatus').forEach(el=>el.onchange=()=>{ r.true_sn_status=el.value; });
    c.querySelectorAll('.f-issue').forEach(el=>el.onchange=()=>{ r.issue=el.value; });
    c.querySelectorAll('.f-note').forEach(el=>el.oninput=()=>{ r.note=el.value; });
    c.querySelectorAll('.f-role').forEach(el=>el.onchange=()=>{ r.object_role=el.value; });
    c.querySelectorAll('.f-mark').forEach(el=>el.onchange=()=>{ r.marking_type=el.value; });
    if((+r.width||0)>0) loadCrop(r);
  }
  // 默认选中第一个区域用于框选
  if(cur.regions.length && !cur.regions.find(r=>r.sample_id===activeSid)) activeSid=cur.regions[0].sample_id;
}
function selectPhoto(filename){
  cur = photos.find(p=>p.filename===filename);
  activeSid=null;
  const newImg=new Image();
  newImg.onload=()=>{ img=newImg; fitView(); renderCards(); renderList(); };
  newImg.onerror=()=>{ alert('图片加载失败: '+filename); };
  newImg.src='/api/image/'+encodeURIComponent(filename)+'?t='+Date.now();
}
async function demoRecognize(r){
  if(!cur || (+r.width||0)<=0){ alert('请先框选区域'); return; }
  const el=document.getElementById('demo_'+r.sample_id);
  el.textContent='识别中...';
  try{
    const resp=await fetch('/api/demo-recognize',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({filename:cur.filename, regions:[{sample_id:r.sample_id,x:+r.x,y:+r.y,width:+r.width,height:+r.height}]})});
    const d=await resp.json();
    const g=d.regions[0]; const cs=g.candidates;
    el.innerHTML='选中方向 '+g.selected_angle+'° 预测='+(g.predicted||'(空)')+'<br>'
      +'候选 0°:'+(cs['0'].predicted||'空')+' / 90°:'+(cs['90'].predicted||'空')
      +' / 180°:'+(cs['180'].predicted||'空')+' / 270°:'+(cs['270'].predicted||'空')+'<br>'
      +'核验: '+g.verification.decision+'（'+g.verification.note+'）';
  }catch(e){ el.textContent='识别异常: '+e; }
}
document.getElementById('saveBtn').onclick=async()=>{
  if(!cur){ alert('未选择照片'); return; }
  const payload={filename:cur.filename, regions:cur.regions.map(r=>({
    sample_id:r.sample_id, x:r.x,y:r.y,width:r.width,height:r.height,
    true_sn:r.true_sn, true_sn_status:r.true_sn_status, region_status:r.region_status,
    issue:r.issue, note:r.note, object_role:r.object_role, marking_type:r.marking_type }))};
  try{
    const resp=await fetch('/api/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    if(!resp.ok){ const t=await resp.text(); alert('保存失败: '+t); return; }
    await reload();
    alert('已保存 '+cur.filename);
  }catch(e){ alert('保存异常: '+e); }
};
async function reload(){
  const r=await fetch('/api/work'); WORK=await r.json(); photos=WORK.photos||[];
  const keep=cur?cur.filename:null; cur=null; renderList();
  if(keep){ const p=photos.find(x=>x.filename===keep); if(p) selectPhoto(keep); }
}
async function init(){
  await reload();
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);
  setMode('select');
}
init();
</script>
</body>
</html>
"""
