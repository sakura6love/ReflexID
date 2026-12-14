import { api, csrfToken } from "./api.js";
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
  if (name === "tasks") {
    loadTasks().then(() => {
      if (state.view === "tasks") renderTasks();
    }).catch(error => toast(error.message, "err"));
  }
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

function deviceIcon(category) {
  const path = category.includes("手机") ? "M8 3h8q2 0 2 2v14q0 2-2 2H8q-2 0-2-2V5q0-2 2-2ZM11 18h2"
    : category.includes("笔记本") ? "M4 16V6q0-1 1-1h14q1 0 1 1v10M2 16h20l-2 3H4zM10 9l-2 2 2 2m4-4 2 2-2 2"
    : "M5 3h14v18H5ZM5 8h14M8 5.5h1M16 14a4 4 0 1 1-8 0 4 4 0 1 1 8 0";
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="${path}"/></svg>`;
}

function renderHome() {
  const container = $("#view-home");
  if (!state.templates.length) {
    container.innerHTML = `<div class="skeleton" style="height:120px;margin-bottom:14px"></div>
      <div class="skeleton" style="height:120px"></div>`;
  } else {
    const previousModel = $("#deviceModel")?.value || "";
    const cards = state.templates
      .map((tpl) => {
        const active = state.selectedTemplate === tpl.key;
        const badge = tpl.policy && tpl.policy.coframe_required
          ? `<span class="chip warn">需同框</span>`
          : `<span class="chip ok">可分拍</span>`;
        return `<button aria-pressed="${active}" class="tpl ${active ? "is-selected" : ""}" data-action="pick-template" data-key="${esc(tpl.key)}">
          <div class="tpl-top">
            <span class="device-art">${deviceIcon(tpl.category)}</span><span class="tpl-name">${esc(tpl.name)}</span>
            <span class="tpl-check"></span>
          </div>
          <div class="tpl-meta">
            <span class="chip">${esc(tpl.delivery)}</span>
            ${badge}
          </div>
          <div class="tpl-sum">${esc(tpl.summary)}</div>
        </button>`;
      })
      .join("");
    container.innerHTML = `
      ${state.task && state.task.decision?.status !== "pass" ? `<button class="resume-task" data-action="goto" data-nav="verify">
        <span>继续上次任务<strong>${esc(state.task.task.template_name)}</strong></span>
        <span>已采 ${state.task.progress.done} / ${state.task.progress.total}　›</span></button>` : ""}
      <p class="eyebrow">新建任务 · 规则模板</p>
      <h1 class="page-title">今天配送什么？</h1>
      <p class="page-sub">选择与订单匹配的采集方案</p>
      <div class="tpl-list">${cards}</div>
      <div class="card">
        <div class="card-head"><span class="card-title">设备信息（选填）</span><span class="card-note">仅用于报告标注</span></div>
        <div class="field" style="margin-top:0">
          <label for="deviceModel">型号</label>
          <input class="input" id="deviceModel" value="${esc(previousModel)}" placeholder="例如 ThinkPad E14 Gen5" autocomplete="off" />
        </div>
        <button class="btn primary wide" style="margin-top:16px" data-action="create-task">
          ${icons.scan} 生成清单并开始拍摄
        </button>
      </div>
      <p class="small muted">示例模板仅用于预检，请以订单实际要求为准。</p>`;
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
      return `<article class="task-entry"><button class="task-card" data-action="open-task" data-id="${esc(task.id)}">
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
      </button><button class="remove-task" data-action="delete-task" data-id="${esc(task.id)}">删除任务</button></article>`;
    })
    .join("");
  container.innerHTML = `
    <p class="eyebrow">Step 2 · 任务清单</p>
    <h1 class="page-title">配送任务</h1>
    <p class="page-sub">按任务逐台采集，材料齐全后再提交官方审核。</p>
    <div style="display:grid;gap:12px">${cards}</div>`;
}

async function refreshEvidence(taskId) {
  await api.post(`/api/tasks/${taskId}/decide`, {});
  const updated = await api.get(`/api/tasks/${taskId}`);
  if (state.task?.task.id !== taskId) return;
  state.task = updated;
  if (state.view === "report") renderReport();
  if (state.view === "verify") renderVerify();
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
  if (state.view !== "capture" || !video || !canvas) return;
  teardownCamera();
  const camera = new GuidanceCamera({
    video,
    canvas,
    onState: ({ hint, metrics, quiet, diagnostics }) => state.camera === camera && updateHint(hint, metrics, quiet, diagnostics),
    onScan: (data) => {
      // 识别段数仅在诊断展示，主界面 scanState 由引导状态驱动
      if (data && Array.isArray(data.detections)) state.recognizedTextCount = data.detections.length;
    },
    onError: (error) => toast(error.message, "err"),
  });
  camera.setMode(mode);
  camera.setItemHint(currentItem().item_key);
  state.camera = camera;
  try {
    await camera.start();
    if (state.camera !== camera || state.view !== "capture") {
      camera.stop();
      return;
    }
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
  $("#hintSub").textContent = hint.sub || "";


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
  if (ss) ss.textContent = hint.ready ? "可以拍摄" : hint.code === "overview" ? "同框取景" : hint.code === "attr" ? "辅助材料" : SCAN_STATE_TEXT[hint.code] || "调整画面";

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
    toast("已停止等待，请在清单核对保存状态");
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
      credentials: "same-origin", headers: { "X-CSRF-Token": csrfToken() },
    });
    if (!resp.ok) {
      const failure = await resp.json().catch(() => ({}));
      throw new Error(failure.detail || `上传失败 (${resp.status})`);
    }
    const data = await resp.json();
    await refreshEvidence(state.task.task.id);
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

function captureMessage(item, data) {
  const quality = data.quality || {};
  const verdict = quality.verdict || {};
  if (verdict.level === "bad") {
    if (verdict.issues?.includes("glare")) return "侧移手机，让亮斑离开文字后重拍";
    if (verdict.issues?.includes("too_dark")) return "移到侧光处，避开手和手机的阴影后重拍";
    return "靠稳手肘，等文字清晰后重拍";
  }
  if (item.kind === "attr") return "请核对屏幕内容和设备边缘是否完整";
  if (item.kind === "coframe") return quality.coframe?.both_found
    ? "找到两处标识，请在核验页对照原图确认" : "把两个标签朝向镜头，靠近到两处文字都清楚";
  if (data.result?.status === "review") return "识别不确定，请核对原图后录入或重拍";
  if (!data.result?.plausible) return "未找到可靠序列号，请只对准 SN 一行重拍";
  return "对照原图检查易混字符，如 0 和 O、5 和 S";
}

function showResultSheet(data, item) {
  const result = data.result || {};
  const quality = data.quality || {};
  const verdict = quality.verdict || {};
  const sn = result.status === "ok" && result.plausible !== false ? result.predicted_sn : "";
  const message = captureMessage(item, data);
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
    ${item.kind === "sn" && sn ? `<div class="sn-read">${esc(sn)}</div>` : ""}
    <p>${esc(message)}</p>
    ${item.kind === "sn" && !sn ? candHtml : ""}
    <div class="sheet-actions">
      <button class="btn ghost" data-action="retake">重拍</button>
      <button class="btn primary" data-action="accept-capture">查看核验</button>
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

function itemBadge(item, cap) {
  if (!cap) return `<span class="chip">${item.required ? "待补拍" : "选拍"}</span>`;
  const manual = cap.manual;
  const result = cap.result;
  const warn = (text) => `<span class="chip warn">${esc(text)}</span>`;
  if (cap.quality?.verdict?.level === "bad") return warn("质量不足");
  if (manual?.action === "reject") return warn("已判废");
  if (item.kind === "coframe" && cap.quality?.coframe?.both_found && manual?.action === "coframe") return '<span class="chip ok">已核对同框</span>';
  if (item.kind === "coframe") return warn(cap.quality?.coframe?.both_found ? "待核对身份" : "未找到两处标识");
  if (item.kind !== "sn") return '<span class="chip ok">已拍摄</span>';
  if (manual?.action === "correct") return `<span class="chip ok">人工 · ${esc(manual.corrected_sn)}</span>`;
  if (result?.status !== "ok" || result.plausible === false || !result.predicted_sn) return warn("未识别");
  return `<span class="chip ok">${esc(manual?.corrected_sn || result.predicted_sn)}</span>`;
}

function reviewCardHtml(task) {
  const items = (task.items || []).filter((item) => ["sn", "coframe"].includes(item.kind));
  if (!items.length) return "";
  const capsByItem = {};
  (task.captures || []).forEach((c) => { (capsByItem[c.item_key] = capsByItem[c.item_key] || []).push(c); });
  const rows = items.map((item) => {
    const caps = capsByItem[item.item_key] || [];
    const cap = caps[caps.length - 1];
    if (!cap || !cap.result) {
      return `<div class="small muted">${esc(item.label)}：暂无可用采集</div>`;
    }
    if (item.kind === "coframe" || cap.quality?.verdict?.level === "bad") {
      const eligible = cap.quality?.verdict?.level !== "bad" && cap.quality?.coframe?.both_found;
      return `<div class="review-row">
        <strong>${esc(item.label)}</strong>
        <a target="_blank" rel="noopener" href="${esc(cap.image_url)}"><img alt="查看完整原图" style="width:100%;max-height:240px;object-fit:contain" src="${esc(cap.thumb_url)}"></a>
        ${itemBadge(item, cap)}
        ${!eligible ? `<button class="btn ghost" data-action="shoot-item" data-item="${esc(item.item_key)}">重新拍摄</button>`
          : cap.manual?.action === "coframe" ? "" : `<button class="btn primary" data-action="review-coframe" data-cap="${esc(cap.id)}">核对包装与机身</button>`}
      </div>`;
    }
    const pred = cap.result.predicted_sn || "—";
    const man = cap.manual
      ? (cap.manual.action === "correct" ? `已修正为 ${cap.manual.corrected_sn || ""}` : cap.manual.action === "reject" ? "已判废" : "已确认")
      : "未复核";
    return `<div class="review-row">
      <a href="${esc(cap.image_url)}" target="_blank" rel="noopener" class="review-photo">
        <img src="${esc(cap.thumb_url)}" alt="查看原图"/>
        <div><strong>${esc(item.label)}</strong><div class="mono">${esc(pred)}</div>
          <span class="small" role="status" style="color:var(--accent)">${esc(man)}</span></div>
        <span>原图 ↗</span>
      </a>
      <input class="input" id="review-${esc(cap.id)}" aria-label="${esc(item.label)}修正序列号" placeholder="如需修正，请输入完整 SN" autocomplete="off"/>
      <div class="review-actions">
        <button class="btn ghost" data-action="review-confirm" data-cap="${esc(cap.id)}">确认</button>
        <button class="btn ghost" data-action="review-correct" data-cap="${esc(cap.id)}">修正</button>
        <button class="btn ghost" data-action="review-reject" data-cap="${esc(cap.id)}">判废</button>
      </div>
    </div>`;
  }).join("");
  return `<div class="card"><div class="card-head"><span class="card-title">人工复核（对照原图）</span>
    <span class="card-note">保留原始识别记录</span></div>
    <div style="display:grid;gap:8px">${rows}</div></div>`;
}

async function submitReview(taskId, capId, action) {
  try {
    let sn = "";
    if (action === "correct") {
      const el = document.getElementById(`review-${capId}`);
      sn = el ? el.value.trim() : "";
      if (!sn) { toast("请填写修正后的 SN", "err"); return; }
    }
    await api.post(`/api/tasks/${taskId}/captures/${capId}/review`, { action, sn });
    await refreshEvidence(taskId);
    if (state.view !== "verify" || state.task?.task.id !== taskId) return;
    renderVerify();
    document.getElementById(`review-${capId}`)?.closest(".review-row")?.scrollIntoView({ block: "nearest" });
  } catch (error) {
    toast(error.message, "err");
  }
}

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

      // 读到「字面上不像 SN」的乱码时不能当成 ok：那只是 OCR 的误识别，
      // 必须显示为需重拍，否则核验页会把乱码当成有效序列号。
      const statusChip = itemBadge(item, latest);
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
    ${reviewCardHtml(state.task)}
    <button class="btn primary wide" style="margin-top:14px" data-action="goto" data-nav="report">查看报告</button>`;
}

async function runDecide() {
  if (!state.task) return;
  try {
    await refreshEvidence(state.task.task.id);
    $("#view-verify .verdict")?.scrollIntoView({ block: "center" });
  } catch (error) {
    toast(error.message, "err");
  }
}

/* ------------------------------------------------------------------ 报告页 */

function serialComparison(items, current) {
  const rows = items.filter(item => item.kind === "sn").map(item => {
    const cap = current.get(item.item_key);
    const usable = cap && cap.quality?.verdict?.level !== "bad" && cap.manual?.action !== "reject";
    const serial = usable ? cap.manual?.corrected_sn || cap.result?.predicted_sn : "";
    return { label: item.label, serial: serial || "" };
  });
  if (rows.length !== 2 || rows.some(row => !row.serial)) return "";
  return rows.map((row, index) => {
    const other = rows[1 - index].serial;
    const digits = Array.from(row.serial, (char, pos) =>
      char === other[pos] ? esc(char) : `<mark>${esc(char)}</mark>`).join("");
    return `<div class="serial-line"><span>${esc(row.label)}</span><b>${digits}</b></div>`;
  }).join("");
}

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
  const items = state.task.items;
  const current = new Map(captures.map(cap => [cap.item_key, cap]));
  const required = items.filter(item => item.required);
  const count = required.filter(item => current.has(item.item_key)).length;
  const checks = decision?.checks || [];
  const consistency = checks.find(check => check.key === "dual_consistency");
  const independent = checks.find(check => check.key === "evidence_independence");
  const rows = items.map(item => {
    const cap = current.get(item.item_key);
    const label = cap ? "重拍" : item.required ? "补拍" : "拍摄";
    return `<div class="result-row"><div><strong>${esc(item.label)}</strong>
      ${itemBadge(item, cap)}</div>
      <button class="btn ghost" data-action="shoot-item" data-item="${esc(item.item_key)}">${label}</button></div>`;
  }).join("");
  const reportCard = `<div class="card">
    <div class="card-head"><span class="card-title">预检报告</span><span class="card-note">必拍 ${count} / ${required.length}</span></div>
    <div class="bar"><i style="width:${count * 100 / (required.length || 1)}%"></i></div>
    ${rows}
    <div class="comparison"><strong>SN 一致性</strong>
      ${serialComparison(items, current)}
      <p>${esc(consistency?.detail || (decision ? "等待两侧可用序列号" : "请先运行核验"))}</p>
      ${independent ? esc(independent.detail) : ""}
      <button class="btn ghost wide" data-action="goto" data-nav="verify">核对原图与序列号</button>
    </div></div>`;
  const evidence = [...captures].reverse().map(cap => {
    const active = current.get(cap.item_key) === cap;
    const label = items.find(item => item.item_key === cap.item_key)?.label || cap.item_key;
    return `<a class="evidence" href="${esc(cap.image_url)}" target="_blank" rel="noopener">
      <img src="${esc(cap.thumb_url || cap.image_url)}" alt="查看${esc(label)}原图"/>
      <span class="tag">${active ? "当前" : "已替换"}</span>
      <div class="cap">${esc(label)}</div></a>`;
  }).join("");

  container.innerHTML = `
    <p class="eyebrow">Step 5 · 任务报告</p>
    <h1 class="page-title">核验结论</h1>
    <p class="page-sub">${esc(task.template_name)} · ${
      task.created_at ? new Date(task.created_at.replace(" ", "T")).toLocaleString("zh-CN", { hour12: false }) : ""
    }</p>
    <div class="verdict ${status}">
      <div class="label">${status === "pass" ? "材料齐全" : status === "fail" ? "存在不一致" : decision ? "需复核" : "待核验"}</div>
      <div class="head">${esc(headline)}</div>
      <div class="sub">${esc(task.device_model || "未填型号")}</div>
    </div>
    ${reportCard}
    <div class="card">
      <div class="card-head"><span class="card-title">证据照片（${(captures || []).length}）</span>
        <span class="card-note">点击查看原图</span></div>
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
    closeSheet();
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
  if (action === "delete-task") {
    const taskId = trigger.dataset.id;
    const task = state.tasks.find(entry => entry.id === taskId);
    if (!task || !window.confirm(`删除「${task.template_name}」及其采集记录？删除后无法恢复。`)) return;
    trigger.disabled = true;
    try {
      const deletion = await api.del(`/api/tasks/${taskId}`);
      state.tasks = state.tasks.filter(entry => entry.id !== taskId);
      if (state.task?.task.id === taskId) {
        state.task = null;
        state.itemKey = null;
        state.lastCapture = null;
        $("#view-verify").replaceChildren();
        $("#view-report").replaceChildren();
      }
      renderTasks();
      toast(deletion.retained ? "任务已删除，部分图片文件未清理" : "已删除任务", "ok");
    } catch (error) {
      trigger.disabled = false;
      toast(error.message, "err");
    }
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
  if (action === "review-coframe") {
    if (state.task && window.confirm("请对照原图，确认包装与机身同时入镜，两处标识分别属于包装和机身。确认后会记录本次人工核验。")) {
      await submitReview(state.task.task.id, trigger.dataset.cap, "coframe");
    }
    return;
  }
  if (action === "review-confirm" || action === "review-correct" || action === "review-reject") {
    if (state.task) {
      await submitReview(state.task.task.id, trigger.dataset.cap,
        action === "review-confirm" ? "confirm" : action === "review-correct" ? "correct" : "reject");
    }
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
  const taskId = state.task.task.id;
  const item = currentItem();
  const holder = $("#photoResult");
  holder.innerHTML = `<div class="row" style="gap:8px"><span class="spinner"></span><span class="small muted">上传并识别中…</span></div>`;
  const form = new FormData();
  form.append("item_key", state.itemKey);
  form.append("mode", currentItem().kind === "coframe" ? "coframe" : "single");
  try {
    form.append("file", await shrinkForUpload(file), "photo.jpg");
    const data = await api.form(`/api/tasks/${taskId}/captures`, form);
    await refreshEvidence(taskId);
    if (state.task?.task.id !== taskId) return;
    // 字面不像 SN 时按「没读到」处理：乱码不能当成识别成功
    const sn = item.kind === "sn" && data.result.status === "ok" && data.result.plausible ? data.result.predicted_sn : "";
    const verdictText = captureMessage(item, data);
    holder.innerHTML = `
      <img src="${esc(data.thumb_url)}" style="width:100%;border-radius:12px;border:1px solid var(--line)" />
      <div class="sn-read ${sn ? "" : "none"}" style="font-size:20px">${sn ? esc(sn) : "照片已保存"}</div>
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
