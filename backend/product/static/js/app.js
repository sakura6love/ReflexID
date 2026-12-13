import { api } from "./api.js";
import { $, $$, esc, icons, relTime, toast, openSheet, closeSheet, showLoading, arrowSvg } from "./ui.js";

// camera.js 跟随入口资源版本，避免手机命中旧缓存（黑屏相关修复必须随新版本生效）。
const _assetVersion = new URL(import.meta.url).search;
const { GuidanceCamera, CameraError, cameraSupported, isSecure } = await import("./camera.js" + _assetVersion);

const state = {
  templates: [],
  selectedTemplate: null,
  tasks: [],
  task: null,
  itemKey: null,
  view: "home",
  camera: null,
  lastCapture: null,
  engineReady: false,
  deployVersion: null,
  recognizedTextCount: null,
  user: null,
  shooting: false,
};

const VIEW_TITLES = {
  home: "建任务",
  tasks: "任务清单",
  capture: "智能拍摄",
  verify: "信息核验",
  report: "任务报告",
};

/* ------------------------------------------------------------------ 路由 */

function setView(name, options = {}) {
  if (!VIEW_TITLES[name]) name = "home";
  if (state.view === "capture" && name !== "capture") teardownCamera();
  state.view = name;
  $$(".view").forEach((node) => node.classList.toggle("is-active", node.dataset.view === name));
  $$(".tab").forEach((node) => node.classList.toggle("is-active", node.dataset.nav === name));
  document.body.classList.toggle("cam-mode", name === "capture");
  const renderers = { capture: renderCapture, home: renderHome, tasks: renderTasks, verify: renderVerify, report: renderReport };
  if (renderers[name]) guardRender(name, renderers[name]);
  if (!options.silent) window.scrollTo({ top: 0 });
}

/* 任何一页渲染出错都不留白屏：把错误显示出来，并提示可以回上一页 */
function guardRender(name, render) {
  try {
    render();
  } catch (error) {
    console.error(`render ${name} failed`, error);
    const container = document.querySelector(`#view-${name}`);
    if (container) {
      container.innerHTML = `<div class="card">
        <div class="card-title">这一页没能加载</div>
        <p class="small muted">${esc(String(error && error.message ? error.message : error))}</p>
        <button class="btn ghost" data-action="goto" data-nav="home">回到开始</button>
      </div>`;
    }
  }
}

/* ------------------------------------------------------------------ 顶栏引擎状态 */

async function refreshEngine() {
  const pill = $("#enginePill");
  const text = $("#engineText");
  try {
    const res = await fetch("/api/ready", { cache: "no-store" });
    const data = await res.json();
    state.engineReady = !!data.model_loaded;
    pill.classList.toggle("is-ready", state.engineReady);
    pill.classList.toggle("is-loading", !state.engineReady);
    text.textContent = state.engineReady ? "识别引擎就绪" : "模型加载中";
  } catch {
    pill.classList.remove("is-ready");
    text.textContent = "离线";
  }
}

/* ------------------------------------------------------------------ 首页 */

function renderHome() {
  const container = $("#view-home");
  if (!state.templates.length) {
    container.innerHTML = `<div class="skeleton" style="height:120px;margin-bottom:14px"></div>
      <div class="skeleton" style="height:120px"></div>`;
  } else {
    const cards = state.templates
      .map((tpl) => {
        const active = state.selectedTemplate === tpl.key;
        const badge = tpl.policy && tpl.policy.coframe_required
          ? `<span class="chip warn">需同框</span>`
          : `<span class="chip ok">可分拍</span>`;
        return `<button class="tpl ${active ? "is-selected" : ""}" data-action="pick-template" data-key="${esc(tpl.key)}">
          <div class="tpl-top">
            <span class="tpl-name">${esc(tpl.name)}</span>
            <span class="tpl-check"></span>
          </div>
          <div class="tpl-meta">
            <span class="chip">${esc(tpl.region)}</span>
            <span class="chip">${esc(tpl.category)}</span>
            <span class="chip">${esc(tpl.delivery)}</span>
            ${badge}
          </div>
          <div class="tpl-sum">${esc(tpl.summary)}</div>
        </button>`;
      })
      .join("");
    container.innerHTML = `
      <p class="eyebrow">Step 1 · 规则模板</p>
      <h1 class="page-title">先选规则，再开始拍</h1>
      <p class="page-sub">不同地区、品类、配送方式要求的材料不同。选错模板会导致白拍。</p>
      <div class="tpl-list">${cards}</div>
      <div class="card">
        <div class="card-head"><span class="card-title">设备信息（选填）</span><span class="card-note">仅用于报告标注</span></div>
        <div class="field" style="margin-top:0">
          <label for="deviceModel">型号</label>
          <input class="input" id="deviceModel" placeholder="例如 ThinkPad E14 Gen5" autocomplete="off" />
        </div>
        <button class="btn primary wide" style="margin-top:16px" data-action="create-task">
          ${icons.scan} 生成采集清单
        </button>
      </div>
      <div class="card tight" style="margin-top:14px">
        <div class="row between">
          <span class="small muted">拍摄前提示</span>
          <span class="chip">v1.0</span>
        </div>
        <p class="small muted" style="margin:10px 0 0;line-height:1.65">
          手机浏览器需要 <b>HTTPS</b> 才能实时调用摄像头；HTTP 下仍可用「拍照预检」完成上传与诊断。
        </p>
      </div>`;
  }
}

async function createTask() {
  const key = state.selectedTemplate;
  if (!key) {
    toast("先选一个规则模板", "err");
    return;
  }
  const model = ($("#deviceModel") || {}).value || "";
  try {
    const res = await api.post("/api/tasks", { template_key: key, device_model: model });
    await loadTask(res.task_id);
    toast("采集清单已生成，直接开始拍第一项", "ok");
    // 建完就进拍摄页，少一步点击：演示和现场采集都是「立即可拍」更顺
    setView("capture");
  } catch (error) {
    toast(error.message, "err");
  }
}

/* ------------------------------------------------------------------ 清单 */

async function loadTasks() {
  const data = await api.get("/api/tasks");
  state.tasks = data.tasks || [];
}

function renderTasks() {
  const container = $("#view-tasks");
  if (!state.tasks.length) {
    container.innerHTML = `
      <p class="eyebrow">Step 2 · 任务清单</p>
      <h1 class="page-title">还没有采集任务</h1>
      <p class="page-sub">建一个任务，系统会按当地规则生成要拍的内容。</p>
      <div class="empty">
        ${icons.tick}
        <div style="margin-top:6px">暂无任务</div>
        <button class="btn primary" style="margin-top:16px" data-action="goto" data-nav="home">去建任务</button>
      </div>`;
    return;
  }
  const cards = state.tasks
    .map((task) => {
      const pct = task.required_total ? Math.round((task.captured / task.required_total) * 100) : 0;
      const decided = task.decision_status;
      const badge = decided === "pass"
        ? `<span class="chip ok">可提交</span>`
        : decided === "fail"
        ? `<span class="chip danger">不一致</span>`
        : decided === "review"
        ? `<span class="chip warn">待补齐</span>`
        : `<span class="chip">采集中</span>`;
      return `<button class="task-card" data-action="open-task" data-id="${esc(task.id)}">
        <div class="card">
          <div class="task-title-row">
            <div>
              <div class="task-name">${esc(task.template_name)}</div>
              <div class="task-meta">${esc(task.device_model || "未填型号")} · ${esc(relTime(task.created_at))}</div>
            </div>
            ${badge}
          </div>
          <div class="progress-wrap">
            <div class="bar"><i style="width:${pct}%"></i></div>
            <span class="progress-num">${task.captured}/${task.required_total}</span>
          </div>
        </div>
      </button>`;
    })
    .join("");
  container.innerHTML = `
    <p class="eyebrow">Step 2 · 任务清单</p>
    <h1 class="page-title">今天的核验任务</h1>
    <p class="page-sub">按任务逐台采集，材料齐全后再提交官方审核。</p>
    <div style="display:grid;gap:12px">${cards}</div>`;
}

async function loadTask(taskId) {
  const data = await api.get(`/api/tasks/${taskId}`);
  state.task = data;
  const items = data.items || [];
  const next = items.find((item) => item.required && !(data.captures || []).some((c) => c.item_key === item.item_key));
  state.itemKey = (next && next.item_key) || (items[0] && items[0].item_key) || null;
  return data;
}

/* ------------------------------------------------------------------ 拍摄页 */

function teardownCamera() {
  if (state.camera) {
    state.camera.stop();
    state.camera = null;
  }
}

function renderCapture() {
  const container = $("#view-capture");
  if (!state.task) {
    container.innerHTML = `
      <div style="padding:80px 22px;text-align:center">
        <div class="empty" style="border:0">
          ${icons.scan}
          <div style="margin-top:10px">先选择一个采集任务</div>
          <button class="btn primary" style="margin-top:16px" data-action="goto" data-nav="tasks">去任务清单</button>
        </div>
      </div>`;
    return;
  }

  const task = state.task;
  const items = task.items || [];
  const current = items.find((i) => i.item_key === state.itemKey) || items[0];
  if (!current) return;
  state.itemKey = current.item_key;
  const mode = current.kind === "coframe" ? "coframe" : "single";

  if (!cameraSupported() || !isSecure()) {
    container.innerHTML = photoFallbackHtml(task, current);
    return;
  }

  const currentIndex = Math.max(1, items.findIndex((i) => i.item_key === current.item_key) + 1);
  const requiredTotal = items.filter((i) => i.required).length;
  const requiredDone = task.progress && typeof task.progress.done === "number" ? task.progress.done : "—";

  container.innerHTML = `
    <div class="cam-shell">
      <div class="cam-stage" id="camStage">
        <video class="cam-video" id="camVideo" playsinline muted autoplay></video>
        <canvas class="cam-canvas" id="camCanvas"></canvas>
        <div class="guide-frame" id="guideFrame"><i></i></div>

        <div class="cam-top">
          <button class="icon-btn" data-action="leave-capture" aria-label="关闭">${icons.close}</button>
          <div class="cam-title">
            <b>${esc(current.label)}</b>
            <span>${esc(task.template_name)} · ${mode === "coframe" ? "同框模式" : "单码模式"}</span>
            <span id="itemProgress">第 ${currentIndex}/${items.length} 项 · 必拍 ${requiredDone}/${requiredTotal}</span>
          </div>
          <div class="cam-top-actions">
            <button class="icon-btn" data-action="switch-item" aria-label="切换采集项">${icons.list}</button>
            <button class="icon-btn" data-action="capture-more" aria-label="更多">${icons.more}</button>
          </div>
        </div>

        <div class="cam-diag" id="camDiag" hidden></div>
        <div class="cam-toast" id="camToast"></div>
      </div>

      <div class="cam-hint" id="camHint" aria-live="polite">
        <div class="hint-arrow" id="hintIcon">${icons.scan}</div>
        <div class="hint-body">
          <div class="hint-title" id="hintTitle">正在启动相机…</div>
          <div class="hint-sub" id="hintSub">请允许浏览器访问摄像头</div>
        </div>
      </div>

      <div class="meter-row">
        <div class="meter" id="meterBright"><label>亮度</label><div class="val">–</div><div class="mini-bar"><i></i></div></div>
        <div class="meter" id="meterGlare"><label>反光</label><div class="val">–</div><div class="mini-bar"><i></i></div></div>
        <div class="meter" id="meterSharp"><label>清晰度</label><div class="val">–</div><div class="mini-bar"><i></i></div></div>
      </div>

      <div class="cam-bottom">
        <div class="cam-side">
          <button class="cam-mini-btn" data-action="toggle-torch">${icons.sun} 补光</button>
        </div>
        <button class="shutter" id="shutter" data-action="shoot" aria-label="拍摄"></button>
        <div class="cam-side right">
          <span class="small" id="scanState" style="opacity:.92">正在寻找 SN</span>
          <button class="cam-mini-btn" data-action="leave-capture">完成</button>
        </div>
      </div>
    </div>`;

  requestAnimationFrame(() => startCamera(mode));
}

function photoFallbackHtml(task, item, reason = "") {
  const why = (reason || (!isSecure()
    ? "当前是 HTTP 页面，手机浏览器只在 HTTPS 下允许实时调用摄像头"
    : "当前浏览器不支持实时摄像头画面")).replace(/[。.]$/, "");
  const tip = isSecure()
    ? "摄像头被拒绝后可在浏览器地址栏的权限设置里重新允许；上传的照片同样会做 SN 识别、质量评分与采集建议。"
    : "想要实时引导（自动提示「靠近、避开反光、转正手机」），请通过 HTTPS 访问本页面；HTTP 下仍可用下方按钮上传照片完成诊断。";
  return `
    <div style="padding:24px 18px 40px">
      <p class="eyebrow">拍照预检模式</p>
      <h1 class="page-title">拍一张，立刻诊断</h1>
      <p class="page-sub">
        ${esc(why)}。用系统相机拍摄后上传，仍会得到 SN 识别、质量评分与采集建议。
      </p>
      <div class="card">
        <div class="row between" style="margin-bottom:10px">
          <span class="card-title">${esc(item.label)}</span>
          <span class="chip">${esc(task.template_name)}</span>
        </div>
        <p class="small muted" style="margin:0 0 14px">${esc(item.hint || "")}</p>
        <div class="row" style="gap:10px">
          <label class="btn primary" for="photoInput" style="cursor:pointer;flex:1">
            ${icons.scan} 系统相机拍摄
          </label>
          <label class="btn ghost" for="photoInputLib" style="cursor:pointer;flex:1">
            选择已有照片
          </label>
        </div>
        <input id="photoInput" type="file" accept="image/*" capture="environment" style="display:none" />
        <input id="photoInputLib" type="file" accept="image/*" style="display:none" />
        <div id="photoResult" style="margin-top:16px"></div>
      </div>
      <div class="card tight" style="margin-top:14px">
        <p class="small muted" style="margin:0;line-height:1.7">
          ${esc(tip)}
        </p>
      </div>
      <button class="btn ghost wide" style="margin-top:14px" data-action="leave-capture">返回核验</button>
    </div>`;
}

async function startCamera(mode) {
  const video = $("#camVideo");
  const canvas = $("#camCanvas");
  if (!video || !canvas) return;
  teardownCamera();
  const camera = new GuidanceCamera({
    video,
    canvas,
    onState: ({ hint, metrics, quiet, diagnostics }) => updateHint(hint, metrics, quiet, diagnostics),
    onScan: (data) => {
      // 识别段数仅在诊断展示，主界面 scanState 由引导状态驱动
      if (data && Array.isArray(data.detections)) state.recognizedTextCount = data.detections.length;
    },
    onError: (error) => toast(error.message, "err"),
  });
  camera.setMode(mode);
  camera.setItemHint(currentItem().hint || currentItem().label || "");
  try {
    await camera.start();
    state.camera = camera;
    const torchable = await camera.hasTorch();
    if (!torchable) {
      const btn = document.querySelector('[data-action="toggle-torch"]');
      if (btn) btn.style.display = "none";
    }
  } catch (error) {
    if (error instanceof CameraError) {
      const container = $("#view-capture");
      container.innerHTML = photoFallbackHtml(state.task, currentItem(), error.message);
      toast(error.message, "err");
    }
  }
}

function currentItem() {
  const items = (state.task && state.task.items) || [];
  return items.find((i) => i.item_key === state.itemKey) || items[0] || { label: "", hint: "", item_key: "" };
}

const HINT_ICONS = { scan: icons.scan, sun: icons.sun, glare: icons.glare, hand: icons.hand, rotate: icons.rotate, check: icons.check, arrow: icons.arrow };

const METER_THRESHOLDS = {
  brightness_dark: 46, brightness_warn: 70, brightness_over: 205,
  glare_warn: 0.045, glare_bad: 0.075, sharp_bad: 18, sharp_warn: 40,
};

// 指标语义映射：把原始 metrics 映射为中文语义状态 + 绿/黄/红（ok/warn/bad）
function mapMeterStatus(metrics) {
  const m = metrics || {};
  const b = Number(m.brightness);
  const g = Number(m.glare);
  const s = Number(m.sharpness);
  let brightness_level = "—", brightness_color = "warn";
  if (Number.isFinite(b)) {
    if (b < METER_THRESHOLDS.brightness_dark) { brightness_level = "偏暗"; brightness_color = "bad"; }
    else if (b < METER_THRESHOLDS.brightness_warn) { brightness_level = "偏暗"; brightness_color = "warn"; }
    else if (b > METER_THRESHOLDS.brightness_over) { brightness_level = "过亮"; brightness_color = "warn"; }
    else { brightness_level = "正常"; brightness_color = "ok"; }
  }
  let glare_level = "—", glare_color = "warn";
  if (Number.isFinite(g)) {
    if (g <= METER_THRESHOLDS.glare_warn) { glare_level = "正常"; glare_color = "ok"; }
    else if (g <= METER_THRESHOLDS.glare_bad) { glare_level = "偏多"; glare_color = "warn"; }
    else { glare_level = "偏多"; glare_color = "bad"; }
  }
  let sharpness_level = "—", sharpness_color = "warn";
  if (Number.isFinite(s)) {
    if (s < METER_THRESHOLDS.sharp_bad) { sharpness_level = "模糊"; sharpness_color = "bad"; }
    else if (s < METER_THRESHOLDS.sharp_warn) { sharpness_level = "模糊"; sharpness_color = "warn"; }
    else { sharpness_level = "清晰"; sharpness_color = "ok"; }
  }
  return { brightness_level, brightness_color, glare_level, glare_color, sharpness_level, sharpness_color };
}

const SCAN_STATE_TEXT = {
  starting: "正在启动…", searching: "正在寻找 SN", move_sn: "正在寻找 SN", aim_plate: "请对准机身铭牌",
  bright_area: "亮区较多", dark: "光线不足", glare: "反光偏强", far: "请靠近", center: "请对准",
  tilt_adjust: "微调角度", rotate: "请转正", candidate: "发现 SN 候选", wait_other: "等待另一处 SN", ready: "可拍摄",
};

function updateHint(hint, metrics, quiet, diagnostics) {
  const box = $("#camHint");
  if (!box) return;
  box.className = `cam-hint ${hint.level === "ok" ? "ok" : hint.level === "bad" ? "bad" : "warn"}`;
  const icon = $("#hintIcon");
  if (icon && !quiet) {
    icon.innerHTML = hint.arrow !== undefined ? arrowSvg(hint.arrow) : HINT_ICONS[hint.icon] || icons.scan;
  }
  $("#hintTitle").textContent = hint.title;
  $("#hintSub").textContent = hint.sn ? `已读到 ${hint.sn}` : (hint.sub || "");

  const frame = $("#guideFrame");
  if (frame) frame.classList.toggle("is-ready", !!hint.ready);
  const shutter = $("#shutter");
  if (shutter) shutter.classList.toggle("armed", !!hint.ready);

  const status = mapMeterStatus(metrics);
  const applyMeter = (id, level, color) => {
    const node = $(`#${id}`);
    if (!node) return;
    node.querySelector(".val").textContent = level;
    node.classList.remove("ok", "warn", "bad");
    node.classList.add(color);
    const bar = node.querySelector(".mini-bar > i");
    if (bar) bar.style.width = color === "ok" ? "100%" : color === "warn" ? "62%" : "32%";
  };
  applyMeter("meterBright", status.brightness_level, status.brightness_color);
  applyMeter("meterGlare", status.glare_level, status.glare_color);
  applyMeter("meterSharp", status.sharpness_level, status.sharpness_color);

  const ss = $("#scanState");
  if (ss) ss.textContent = SCAN_STATE_TEXT[hint.code] || "正在寻找 SN";

  const diag = $("#camDiag");
  if (diag) {
    const braw = Number.isFinite(Number(metrics.brightness)) ? Math.round(metrics.brightness) : "—";
    const gratio = Number.isFinite(Number(metrics.glare)) ? `${(metrics.glare * 100).toFixed(1)}%` : "—";
    const sfeat = Number.isFinite(Number(metrics.sharpness)) ? Math.round(metrics.sharpness) : "—";
    const lines = [
      `部署版本: ${state.deployVersion || "未知"}`,
      `亮度: ${braw}（范围 0–255）`,
      `高亮像素占比: ${gratio}`,
      `清晰度特征值: ${sfeat}（显示上限 400）`,
      `已识别文字段数: ${state.recognizedTextCount ?? "—"}`,
    ];
    if (diagnostics) {
      lines.push(`安全上下文:${diagnostics.secureContext} | 支持:${diagnostics.supported}`);
      lines.push(`轨道:${diagnostics.trackState} | 分辨率:${diagnostics.width}x${diagnostics.height}`);
      lines.push(`readyState:${diagnostics.readyState} | paused:${diagnostics.paused} | 首帧:${diagnostics.firstFrameReady} | 播放:${diagnostics.playState}`);
      if (diagnostics.lastError) lines.push(`错误:${diagnostics.lastError.kind || diagnostics.lastError.message || diagnostics.lastError}`);
    }
    diag.textContent = lines.join("\n");
  }
}

async function shoot() {
  if (!state.camera || state.shooting) return; // 防重复点击快门
  state.shooting = true;
  state.camera.setScanning(false);
  const item = currentItem();
  let previewUrl = "";
  try {
    const shot = await state.camera.frameBlob(640, 0.6);
    if (shot && shot.blob) previewUrl = URL.createObjectURL(shot.blob);
  } catch { /* 预览失败不阻塞拍摄 */ }
  const controller = new AbortController();
  const sheet = openSheet(`
    <h3>${esc(item.label)} · 分析中…</h3>
    ${previewUrl ? `<img src="${previewUrl}" style="width:100%;border-radius:12px;border:1px solid var(--line)"/>` : ""}
    <div class="row" style="gap:8px;margin-top:10px"><span class="spinner"></span><span class="small muted">上传并识别中…</span></div>
    <div class="sheet-actions"><button class="btn ghost" data-action="cancel-shot">取消</button></div>`);
  sheet.querySelector('[data-action="cancel-shot"]').onclick = () => {
    controller.abort();
    closeSheet();
    toast("已停止等待；服务端在写库前会丢弃本次上传");
  };
  try {
    const blob = await state.camera.captureBlob();
    if (!blob) throw new Error("相机尚无有效画面，请稍候重试");
    const form = new FormData();
    form.append("item_key", item.item_key);
    form.append("mode", item.kind === "coframe" ? "coframe" : "single");
    form.append("file", blob, "capture.jpg");
    const resp = await fetch(`/api/tasks/${state.task.task.id}/captures`, {
      method: "POST", body: form, signal: controller.signal,
    });
    if (!resp.ok) {
      const text = await resp.text();
      throw new Error(text || `上传失败 (${resp.status})`);
    }
    const data = await resp.json();
    state.lastCapture = data;
    closeSheet();
    showResultSheet(data, item);
  } catch (error) {
    if (!(error && error.name === "AbortError")) {
      closeSheet();
      toast(error.message, "err");
    }
  } finally {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    state.shooting = false;
    if (state.camera) state.camera.setScanning(true);
  }
}

function showResultSheet(data, item) {
  const result = data.result || {};
  const quality = data.quality || {};
  const verdict = quality.verdict || {};
  const sn = result.predicted_sn;
  const candidates = (result.candidates || []).slice(0, 3);
  const candHtml = candidates.length
    ? `<div class="cand-list">${candidates
        .map((c) => `<div class="cand"><span>${esc(c.sn)}</span><em>模型分 ${Number(c.ocr_score).toFixed(3)}</em></div>`)
        .join("")}</div>`
    : "";

  const body = `
    <h3>${esc(item.label)}</h3>
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <span class="chip ${verdict.level === "ok" ? "ok" : verdict.level === "bad" ? "danger" : "warn"}">
        ${verdict.level === "ok" ? "影像可用" : verdict.level === "bad" ? "影像不可用" : "影像偏弱"}
      </span>
      <span class="chip mono">${result.orientation || 0}°</span>
      <span class="chip">${result.elapsed_ms || 0} ms</span>
    </div>
    <div class="sn-read ${sn ? "" : "none"} ${verdict.level === "bad" ? "weak" : ""}">${sn ? esc(sn) : "未识别到 SN"}</div>
    ${sn ? "" : `<p class="small muted" style="margin:0">可以重拍，或先保存让核验页提示补齐。</p>`}
    ${candHtml}
    ${
      quality.facts && quality.facts.message
        ? `<p class="small muted" style="margin:12px 0 0">${esc(quality.facts.message)}</p>`
        : ""
    }
    <div class="sheet-actions">
      <button class="btn ghost" data-action="retake">重拍</button>
      <button class="btn primary" data-action="accept-capture">${sn ? "采用这张" : "仍然保存"}</button>
    </div>`;
  const sheet = openSheet(body);
  sheet.querySelector('[data-action="retake"]').onclick = () => {
    closeSheet();
    if (state.camera) state.camera.setScanning(true);
  };
  sheet.querySelector('[data-action="accept-capture"]').onclick = async () => {
    closeSheet();
    await loadTask(state.task.task.id);
    teardownCamera();
    setView("verify");
    toast(sn ? `已保存：${sn}` : "已保存，核验时会提示补齐", sn ? "ok" : "");
  };
}

async function pickItemSheet() {
  const items = (state.task && state.task.items) || [];
  const body = `
    <h3>切换采集项</h3>
    <div style="display:grid;gap:8px">
      ${items
        .map(
          (item) => `<button class="btn wide ${item.item_key === state.itemKey ? "primary" : "ghost"}"
            data-item="${esc(item.item_key)}" style="justify-content:space-between">
            <span>${esc(item.label)}</span>
            <span class="small muted">${item.required ? "必拍" : "选拍"}</span>
          </button>`
        )
        .join("")}
    </div>`;
  const sheet = openSheet(body);
  sheet.querySelectorAll("[data-item]").forEach((btn) => {
    btn.onclick = () => {
      state.itemKey = btn.dataset.item;
      closeSheet();
      teardownCamera();
      renderCapture();
    };
  });
}

/* 更多菜单：诊断面板 + 系统相机/相册降级入口 + （仅管理员）云服务状态 */
function openCaptureMoreSheet() {
  const isAdmin = !!(state.user && state.user.role === "admin");
  const statusBtn = isAdmin ? `<button class="btn ghost wide" data-more="status">云服务状态</button>` : "";
  const sheet = openSheet(`
    <h3>更多</h3>
    <div style="display:grid;gap:8px">
      ${statusBtn}
      <button class="btn ghost wide" data-more="diag">诊断面板</button>
      <label class="btn ghost wide" for="photoInput" style="cursor:pointer;justify-content:center">${icons.scan} 系统相机拍摄</label>
      <label class="btn ghost wide" for="photoInputLib" style="cursor:pointer;justify-content:center">从相册选择</label>
      <input id="photoInput" type="file" accept="image/*" capture="environment" style="display:none" />
      <input id="photoInputLib" type="file" accept="image/*" style="display:none" />
      <div id="photoResult"></div>
    </div>
    <div class="sheet-actions"><button class="btn primary" data-more="close">完成</button></div>`);
  if (isAdmin) {
    const sb = sheet.querySelector('[data-more="status"]');
    if (sb) sb.onclick = () => { closeSheet(); openCloudStatusSheet(); };
  }
  sheet.querySelector('[data-more="diag"]').onclick = () => {
    const d = $("#camDiag");
    if (d) d.hidden = !d.hidden;
    closeSheet();
  };
  sheet.querySelector('[data-more="close"]').onclick = () => closeSheet();
}

/* 管理员云服务状态弹层：全部指标来自 /api/admin/diagnostics 真实运行数据 */
async function openCloudStatusSheet() {
  const sheet = openSheet(`
    <h3>云服务状态</h3>
    <div class="status-body" id="statusBody">加载中…</div>
    <div class="sheet-actions">
      <button class="btn ghost" id="statusRefresh">刷新</button>
      <button class="btn primary" data-more="close">完成</button>
    </div>`);
  const body = sheet.querySelector("#statusBody");
  const cell = (label, val, cls) => `<div class="status-cell ${cls || ""}"><span class="status-k">${label}</span><span class="status-v">${val}</span></div>`;
  const render = async () => {
    try {
      const d = await api.get("/api/admin/diagnostics");
      const redis = d.redis_status || {};
      const redisOk = redis.backend === "redis" && redis.connected;
      const redisText = redisOk ? "已连接 DCS" : "未连接（内存降级）";
      const infer = d.last_infer_ms != null ? `${d.last_infer_ms} ms（${d.last_infer_at || ""}）` : "未知";
      body.innerHTML = `<div class="status-grid">
        ${cell("数据库", `${d.db_backend || "—"}${d.db_connected ? "（已连接）" : "（异常）"}`, d.db_connected ? "ok" : "bad")}
        ${cell("Redis", redisText, redisOk ? "ok" : "warn")}
        ${cell("缓存命中", `命中 ${d.cache_hits ?? 0} / 未命中 ${d.cache_misses ?? 0}`)}
        ${cell("OCR 模型", `${(d.ocr && d.ocr.det) || "—"}<br>${(d.ocr && d.ocr.rec) || ""}`)}
        ${cell("部署版本", d.deploy_version || "—")}
        ${cell("最近推理耗时", infer, (d.last_infer_ms != null && d.last_infer_ms > 15000) ? "warn" : "")}
      </div>
      <div class="status-foot">刷新时间 ${new Date().toLocaleTimeString()}</div>`;
    } catch (err) {
      body.textContent = (err && err.message) ? err.message : "加载失败";
    }
  };
  const rf = sheet.querySelector("#statusRefresh");
  if (rf) rf.onclick = render;
  sheet.querySelector('[data-more="close"]').onclick = () => closeSheet();
  await render();
}

/* ------------------------------------------------------------------ 核验页 */

function renderVerify() {
  const container = $("#view-verify");
  if (!state.task) {
    container.innerHTML = `
      <p class="eyebrow">Step 4 · 信息核验</p>
      <h1 class="page-title">还没有打开任务</h1>
      <p class="page-sub">从任务清单里选一个任务，或先新建。</p>
      <button class="btn primary wide" data-action="goto" data-nav="tasks">去任务清单</button>`;
    return;
  }

  const { task, template, items, captures, decision, progress } = state.task;
  const byItem = {};
  (captures || []).forEach((cap) => {
    (byItem[cap.item_key] = byItem[cap.item_key] || []).push(cap);
  });

  const itemRows = items
    .map((item) => {
      const caps = byItem[item.item_key] || [];
      const latest = caps[caps.length - 1];
      const res = latest && latest.result;
      // 读到「字面上不像 SN」的乱码时不能当成 ok：那只是 OCR 的误识别，
      // 必须显示为需重拍，否则核验页会把乱码当成有效序列号。
      const readOk = !!res && res.status === "ok" && res.plausible !== false && !!res.predicted_sn;
      const level = res ? (readOk ? "ok" : "warn") : caps.length ? "warn" : "pending";
      const statusChip =
        level === "ok"
          ? `<span class="chip ok">${esc(res.predicted_sn)}</span>`
          : level === "warn"
          ? `<span class="chip warn">${readOk ? esc(res.predicted_sn) : "需重拍"}</span>`
          : `<span class="chip">待拍</span>`;
      const thumb = latest
        ? `<img src="${esc(latest.thumb_url)}" alt="" style="width:52px;height:52px;object-fit:cover;border-radius:10px;border:1px solid var(--line)" />`
        : `<div style="width:52px;height:52px;border-radius:10px;border:1px dashed var(--line);display:grid;place-items:center;color:var(--muted)">${icons.scan}</div>`;
      return `<button class="check" data-action="shoot-item" data-item="${esc(item.item_key)}"
                style="width:100%;text-align:left;cursor:pointer;background:var(--surface)">
        ${thumb}
        <div class="body">
          <div class="t">${esc(item.label)} ${item.required ? "" : '<span class="small muted">选拍</span>'}</div>
          <div class="d">${esc(item.hint || "")}</div>
        </div>
        <div style="align-self:center">${statusChip}</div>
      </button>`;
    })
    .join("");

  const checks = (decision && decision.checks) || [];
  const checkRows = checks
    .map(
      (check) => `<div class="check ${check.status}">
        <div class="ic">${check.status === "pass" ? "✓" : check.status === "fail" ? "!" : "·"}</div>
        <div class="body">
          <div class="t">${esc(check.label)}</div>
          <div class="d">${esc(check.detail)}</div>
          ${check.next_action ? `<div class="act">→ ${esc(check.next_action)}</div>` : ""}
        </div>
      </div>`
    )
    .join("");

  const summary = (decision && decision.summary) || { pass: 0, warn: 0, fail: 0 };
  const verdict = decision
    ? `<div class="verdict ${decision.status}">
        <div class="label">当前预检结论</div>
        <div class="head">${esc(decision.headline)}</div>
        <div class="sub">通过 ${summary.pass || 0} · 待补 ${summary.warn || 0} · 失败 ${summary.fail || 0}</div>
      </div>`
    : "";

  container.innerHTML = `
    <p class="eyebrow">Step 4 · 信息核验</p>
    <h1 class="page-title">${esc(task.template_name)}</h1>
    <p class="page-sub">${esc(task.device_model || "未填型号")} · 已采 ${progress.done}/${progress.total}</p>
    ${verdict}
    <div class="card">
      <div class="card-head"><span class="card-title">采集清单</span><span class="card-note">点任意一项去拍摄</span></div>
      <div style="display:grid;gap:10px">${itemRows}</div>
    </div>
    <div class="card">
      <div class="card-head"><span class="card-title">规则核验</span>
        <button class="btn ghost" style="padding:7px 12px;font-size:12.5px" data-action="run-decide">重新核验</button>
      </div>
      <div class="check-list">${checkRows || '<p class="small muted" style="margin:0">还没有运行核验</p>'}</div>
    </div>
    <button class="btn primary wide" style="margin-top:14px" data-action="goto" data-nav="report">查看报告</button>`;
}

async function runDecide() {
  if (!state.task) return;
  try {
    const decision = await api.post(`/api/tasks/${state.task.task.id}/decide`, {});
    await loadTask(state.task.task.id);
    renderVerify();
    toast(decision.headline, decision.status === "pass" ? "ok" : decision.status === "fail" ? "err" : "");
  } catch (error) {
    toast(error.message, "err");
  }
}

/* ------------------------------------------------------------------ 报告页 */

function renderReport() {
  const container = $("#view-report");
  if (!state.task) {
    container.innerHTML = `
      <p class="eyebrow">Step 5 · 任务报告</p>
      <h1 class="page-title">暂无报告</h1>
      <p class="page-sub">完成采集后回到核验页运行核验，再生成报告。</p>
      <button class="btn primary wide" data-action="goto" data-nav="tasks">去任务清单</button>`;
    return;
  }
  const { task, captures, decision } = state.task;
  const status = decision ? decision.status : "review";
  const headline = decision ? decision.headline : "尚未核验";
  const reasons = (decision && decision.reasons) || [];

  const evidence = (captures || [])
    .map(
      (cap) => `<div class="evidence">
        <img src="${esc(cap.thumb_url || cap.image_url)}" alt="" />
        <span class="tag">${esc(cap.item_key)}</span>
        <div class="cap"><span>${esc((state.task.items.find((i) => i.item_key === cap.item_key) || {}).label || cap.item_key)}</span>
        <span class="mono">${cap.result && cap.result.predicted_sn ? esc(cap.result.predicted_sn) : "—"}</span></div>
      </div>`
    )
    .join("");

  const reasonHtml = reasons.length
    ? `<div class="card">
        <div class="card-head"><span class="card-title">需要处理的 ${reasons.length} 项</span></div>
        <div style="display:grid;gap:10px">
          ${reasons
            .map(
              (reason) => `<div class="check warn">
                <div class="ic">!</div>
                <div class="body">
                  <div class="t">${esc(reason.label)}</div>
                  <div class="d">${esc(reason.detail)}</div>
                  ${reason.next_action ? `<div class="act">→ ${esc(reason.next_action)}</div>` : ""}
                </div>
              </div>`
            )
            .join("")}
        </div>
      </div>`
    : "";

  container.innerHTML = `
    <p class="eyebrow">Step 5 · 任务报告</p>
    <h1 class="page-title">核验结论</h1>
    <p class="page-sub">${esc(task.template_name)} · ${
      task.created_at ? new Date(task.created_at.replace(" ", "T")).toLocaleString("zh-CN", { hour12: false }) : ""
    }</p>
    <div class="verdict ${status}">
      <div class="label">${status === "pass" ? "材料齐全" : status === "fail" ? "存在不一致" : "需补齐"}</div>
      <div class="head">${esc(headline)}</div>
      <div class="sub">${esc(task.device_model || "未填型号")}</div>
    </div>
    ${reasonHtml}
    <div class="card">
      <div class="card-head"><span class="card-title">证据照片（${(captures || []).length}）</span>
        <span class="card-note">原始照片，未修改</span></div>
      <div class="evidence-grid">${evidence || '<p class="small muted">还没有照片</p>'}</div>
    </div>
    <div class="card">
      <div class="card-head"><span class="card-title">采集信息</span></div>
      <dl class="kv">
        <dt>任务编号</dt><dd>${esc(task.id)}</dd>
        <dt>规则模板</dt><dd>${esc(task.template_key)}</dd>
        <dt>识别引擎</dt><dd>PP-OCRv5 mobile</dd>
        <dt>生成时间</dt><dd>${esc(relTime(task.updated_at))}</dd>
      </dl>
    </div>
    <button class="btn primary wide" style="margin-top:14px" data-action="export">导出证据包（JSON）</button>
    <p class="small muted" style="margin:14px 0 0;line-height:1.7">
      本报告只用于材料完整性与一致性预检，<b>不代表官方核验结论</b>。
      原始照片未经修改，所有识别与判定过程可追溯。
    </p>`;
}

/* ------------------------------------------------------------------ 事件 */

document.addEventListener("click", async (event) => {
  const tab = event.target.closest(".tab");
  if (tab) {
    setView(tab.dataset.nav);
    return;
  }
  const trigger = event.target.closest("[data-action]");
  if (!trigger) return;
  const action = trigger.dataset.action;

  if (action === "goto") {
    setView(trigger.dataset.nav);
    return;
  }
  if (action === "pick-template") {
    state.selectedTemplate = trigger.dataset.key;
    renderHome();
    return;
  }
  if (action === "create-task") {
    await createTask();
    return;
  }
  if (action === "open-task") {
    try {
      await loadTask(trigger.dataset.id);
      setView("verify");
    } catch (error) {
      toast(error.message, "err");
    }
    return;
  }
  if (action === "shoot-item") {
    state.itemKey = trigger.dataset.item;
    setView("capture");
    return;
  }
  if (action === "leave-capture") {
    teardownCamera();
    setView("verify");
    return;
  }
  if (action === "switch-item" || action === "pick-item") {
    pickItemSheet();
    return;
  }
  if (action === "capture-more") {
    openCaptureMoreSheet();
    return;
  }
  if (action === "toggle-diag") {
    const d = $("#camDiag");
    if (d) d.hidden = !d.hidden;
    return;
  }
  if (action === "toggle-torch") {
    if (!state.camera) return;
    const on = await state.camera.toggleTorch();
    trigger.classList.toggle("is-on", !!on);
    return;
  }
  if (action === "shoot") {
    await shoot();
    return;
  }
  if (action === "run-decide") {
    await runDecide();
    return;
  }
  if (action === "export") {
    if (!state.task) return;
    window.open(`/api/tasks/${state.task.task.id}/export`, "_blank");
    return;
  }
});

document.addEventListener("change", async (event) => {
  if (event.target.id !== "photoInput" && event.target.id !== "photoInputLib") return;
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  const holder = $("#photoResult");
  holder.innerHTML = `<div class="row" style="gap:8px"><span class="spinner"></span><span class="small muted">上传并识别中…</span></div>`;
  const form = new FormData();
  form.append("item_key", state.itemKey);
  form.append("mode", currentItem().kind === "coframe" ? "coframe" : "single");
  form.append("file", await shrinkForUpload(file), "photo.jpg");
  try {
    const data = await api.form(`/api/tasks/${state.task.task.id}/captures`, form);
    // 字面不像 SN 时按「没读到」处理：乱码不能当成识别成功
    const sn = data.result.plausible === false ? "" : data.result.predicted_sn;
    const quality = data.quality || {};
    const verdict = quality.verdict || {};
    const ISSUE_TEXT = {
      too_dark: "画面偏暗：靠近光源或开灯再拍",
      glare: "有反光：换一个角度，避开灯管直射",
      blurry: "不够清晰：拿稳或点屏幕重新对焦",
      overexposed: "过曝了：避开强光或降低曝光",
    };
    const issues = (verdict.issues || []).map((key) => ISSUE_TEXT[key] || key);
    const verdictText = issues.length
      ? issues.join("；")
      : sn
      ? "画面质量合格，可以进入核验"
      : data.result.plausible === false
      ? "读到的是乱码，请把 SN 转正、拉近后重拍"
      : "画面清晰，但没有读到 SN：请把 SN 字符框在画面中间、占宽 1/3 以上";
    holder.innerHTML = `
      <img src="${esc(data.thumb_url)}" style="width:100%;border-radius:12px;border:1px solid var(--line)" />
      <div class="sn-read ${sn ? "" : "none"}" style="font-size:20px">${sn ? esc(sn) : "未识别到 SN"}</div>
      <p class="small muted" style="margin:0">${esc(verdictText)}</p>
      <button class="btn primary wide" style="margin-top:12px" data-action="goto" data-nav="verify">回到核验</button>`;
  } catch (error) {
    holder.innerHTML = `<p class="small" style="color:var(--danger)">${esc(error.message)}</p>`;
  }
});

/* ------------------------------------------------------------------ 启动 */

async function shrinkForUpload(file, maxSide = 2048) {
  // 手机直出照片常见 3000–4000 px，原样上传在 2C4G 上要 10 秒以上；
  // 长边压到 2048 后 SN 字符仍远大于识别所需笔画宽度，传输与解码快一个量级。
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    if (scale >= 1) return file;
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    if (bitmap.close) bitmap.close();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.94));
    return blob || file;
  } catch (error) {
    console.warn("shrink failed, upload original", error);
    return file;
  }
}

async function boot() {
  try {
    const meResp = await fetch("/api/auth/me", { cache: "no-store", credentials: "same-origin" });
    if (!meResp.ok) { window.location.href = "/static/login.html"; return; }
    state.user = (await meResp.json()).user;
  } catch { window.location.href = "/static/login.html"; return; }
  refreshEngine();
  setInterval(refreshEngine, 12000);
  try {
    const health = await fetch("/api/health", { cache: "no-store" }).then((r) => r.json());
    state.deployVersion = health.version || null;
  } catch { /* 版本信息缺失不阻塞主流程 */ }
  try {
    const data = await api.get("/api/templates");
    state.templates = data.templates || [];
    state.selectedTemplate = state.templates[0] ? state.templates[0].key : null;
  } catch (error) {
    toast(error.message, "err");
  }
  try {
    await loadTasks();
  } catch {
    state.tasks = [];
  }
  if (state.tasks.length && !state.task) {
    try {
      await loadTask(state.tasks[0].id);
    } catch {
      /* 忽略：首页仍可建任务 */
    }
  }
  renderHome();
  setView("home", { silent: true });
}

document.addEventListener("visibilitychange", () => {
  if (document.hidden && state.view === "capture") {
    if (state.camera) state.camera.setScanning(false);
  } else if (state.view === "capture" && state.camera) {
    state.camera.setScanning(true);
  }
});

boot();
