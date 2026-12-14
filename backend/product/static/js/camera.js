/**
 * 实时采集引导引擎。
 *
 * 分工：
 *  - 本地（每 140ms）：亮度 / 反光 / 清晰度 / 抖动 —— 低延迟，纯 JS，不需要网络。
 *  - 云端（每 2.2s 一帧）：SN 候选、包围盒、方向、候选位置 —— 2 vCPU 上单次约 1-2s。
 *
 * 黑屏防护：
 *  - 不吞 video.play() 异常；明确等待「有效首帧」（videoWidth/Height>0 且 readyState>=2）。
 *  - 首帧未到达前，emit 的 hint 一律 ready=false —— 快门不 armed，也不上传空白帧。
 *  - 记录轨道状态 / 实际分辨率 / 播放状态，供诊断区显示（默认隐藏）。
 *  - 摄像头被占用(NotReadableError)、权限拒绝、超时分别给出不同错误种类。
 */

const WORK_W = 256;
const SCAN_INTERVAL = 2200;
const LOCAL_INTERVAL = 140;
const FIRST_FRAME_TIMEOUT = 6000;

export class CameraError extends Error {
  constructor(kind, message) {
    super(message);
    this.kind = kind; // insecure | denied | inuse | unsupported | play | timeout | unknown
  }
}

export function cameraSupported() {
  return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
}

export function isSecure() {
  return window.isSecureContext || location.hostname === "localhost" || location.hostname === "127.0.0.1";
}

export function followText(anchor, frame, width, height, box, delayed = false) {
  if (!anchor || !frame || frame.length !== anchor.length) return null;
  const [left, top, right, bottom] = box.map((value, index) => Math.round(value * (index % 2 ? height : width)));
  if (left < 0 || top < 0 || right > width || bottom > height || right - left < 3 || bottom - top < 3) return null;
  const indices = [];
  let minimum = 255, maximum = 0;
  for (let row = top; row < bottom; row += Math.max(1, Math.ceil((bottom - top) / 12))) {
    for (let col = left; col < right; col += Math.max(1, Math.ceil((right - left) / 28))) {
      const index = row * width + col;
      indices.push(index);
      minimum = Math.min(minimum, anchor[index]);
      maximum = Math.max(maximum, anchor[index]);
    }
  }
  if (maximum - minimum < 20) return null;
  let cost = Infinity, shiftX = 0, shiftY = 0;
  function search(originX, originY, radius, step) {
    for (let dy = originY - radius; dy <= originY + radius; dy += step) {
      if (top + dy < 0 || bottom + dy > height) continue;
      for (let dx = originX - radius; dx <= originX + radius; dx += step) {
        if (left + dx < 0 || right + dx > width) continue;
        const offset = dy * width + dx;
        let error = 0;
        for (const index of indices) error += Math.abs(anchor[index] - frame[index + offset]);
        const score = error / indices.length + Math.hypot(dx, dy) * 0.08;
        if (score < cost) { cost = score; shiftX = dx; shiftY = dy; }
      }
    }
  }
  search(0, 0, delayed ? 36 : 12, 2);
  search(shiftX, shiftY, 1, 1);
  if (cost > Math.min(39, (maximum - minimum) * 0.31)) return null;
  return box.map((value, index) => value + (index % 2 ? shiftY / height : shiftX / width));
}

export class GuidanceCamera {
  constructor({ video, canvas, onState, onScan, onError }) {
    this.video = video;
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.onState = onState || (() => {});
    this.onScan = onScan || (() => {});
    this.onError = onError || (() => {});

    this.stream = null;
    this.track = null;
    this.facing = "environment";
    this.firstFrameReady = false;
    this.lastError = null;
    this.lastUploadDims = null;

    this.work = document.createElement("canvas");
    this.work.width = WORK_W;
    this.work.height = Math.round((WORK_W * 3) / 4);
    this.wctx = this.work.getContext("2d", { willReadFrequently: true });
    this.prevGray = null;

    this.lastLocal = 0;
    this.lastScanAt = -Infinity;
    this.epoch = 0;
    this.target = null;
    this.misses = 0;
    this.scanInFlight = false;
    this.lastScanResult = null;
    this.scanning = true;
    this.mode = "single";
    this.session = Math.random().toString(36).slice(2, 10);
    this.metrics = {
      brightness: 0, glare: 0, sharpness: 0, motion: 0, glareX: 0.5, glareY: 0.5,
      roi_brightness_mean: 0, roi_glare_ratio: 0, roi_sharpness: 0,
      roi_glare_cx: 0.5, roi_glare_cy: 0.5, roi_valid: false,
    };
    this.running = false;
    this.lastHintKey = "";
    this.stableSince = 0;
    this.stable_hint = null;
    this.pending_key = "";
    this.pending_count = 0;
    this.min_support_frames = 2;
    this.item_hint = "";
  }

  async start(facing) {
    if (!cameraSupported()) {
      throw new CameraError("unsupported", "当前浏览器不支持摄像头调用");
    }
    if (!isSecure()) {
      throw new CameraError("insecure", "摄像头需要 HTTPS 或 localhost");
    }
    this.facing = facing || this.facing || "environment";
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: this.facing },
          width: { ideal: 1920 },
          height: { ideal: 1440 },
        },
        audio: false,
      });
    } catch (error) {
      const name = (error && error.name) || "";
      let kind = "unknown";
      let message = "无法打开摄像头";
      if (name === "NotAllowedError" || name === "SecurityError") {
        kind = "denied"; message = "摄像头权限被拒绝，请在浏览器地址栏权限里重新允许";
      } else if (name === "NotReadableError" || name === "TrackStartError") {
        kind = "inuse"; message = "摄像头可能被其它应用占用，请关闭其它相机应用后重试";
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        kind = "unsupported"; message = "没有找到可用的摄像头";
      }
      this.lastError = { kind, name };
      throw new CameraError(kind, message);
    }

    this.video.srcObject = this.stream;
    this.video.setAttribute("playsinline", "");
    this.video.muted = true;
    this.track = this.stream.getVideoTracks()[0] || null;
    if (!this.track || this.track.readyState !== "live") {
      throw new CameraError("inuse", "摄像头轨道未就绪（可能被占用）");
    }
    this.video.muted = true;
    // 不吞 play() 异常：自动播放被拦截或被系统打断时，必须让上层知道。
    try {
      await this.video.play();
    } catch (error) {
      this.lastError = { kind: "play", message: String(error) };
      throw new CameraError("play", "视频播放被浏览器拦截，请点一下页面后重试");
    }

    await this.waitFirstFrame(FIRST_FRAME_TIMEOUT);
    this.running = true;
    this.loop();
    return this;
  }

  waitFirstFrame(timeout = FIRST_FRAME_TIMEOUT) {
    return new Promise((resolve, reject) => {
      const startedAt = performance.now();
      const tick = () => {
        const v = this.video;
        if (v.videoWidth > 0 && v.videoHeight > 0 && v.readyState >= 2) {
          this.firstFrameReady = true;
          resolve(true);
          return;
        }
        if (performance.now() - startedAt > timeout) {
          this.lastError = { kind: "timeout", message: `首帧超时(${timeout}ms)` };
          reject(new CameraError("timeout", "摄像头没有产生画面（首帧超时），请重试或改用系统相机"));
          return;
        }
        requestAnimationFrame(tick);
      };
      tick();
    });
  }

  async restart(facing) {
    this.stop();
    return this.start(facing);
  }

  setMode(mode) { this.mode = mode; }
  setItemHint(text) { this.item_hint = String(text || ""); }
  setScanning(on) {
    this.scanning = on;
    if (!on) this.resetTracking();
  }

  resetTracking() {
    this.epoch++;
    this.request?.abort();
    this.lastScanResult = null;
    this.lastScanAt = -Infinity;
    this.target = null;
    this.stable_hint = null;
    this.pending_count = 0;
    this.prevGray = null;
    this.misses = 0;
    this.metrics.roi_valid = false;
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
  }

  /** 诊断信息：安全上下文、轨道、实际分辨率、播放状态、首帧是否到达。 */
  diagnostics() {
    const v = this.video;
    const t = this.track;
    return {
      secureContext: isSecure(),
      supported: cameraSupported(),
      running: this.running,
      firstFrameReady: this.firstFrameReady,
      trackState: t ? t.readyState : "none",
      trackMuted: t ? t.muted : null,
      width: v ? v.videoWidth : 0,
      height: v ? v.videoHeight : 0,
      readyState: v ? v.readyState : 0,
      paused: v ? v.paused : null,
      playState: v && typeof v.playState !== "undefined" ? v.playState : "n/a",
      facing: this.facing,
      lastError: this.lastError,
    };
  }

  async toggleTorch() {
    if (!this.track || !this.track.getCapabilities) return false;
    const caps = this.track.getCapabilities();
    if (!caps.torch) return false;
    const current = this.track.getSettings().torch || false;
    await this.track.applyConstraints({ advanced: [{ torch: !current }] });
    return !current;
  }

  async hasTorch() {
    if (!this.track || !this.track.getCapabilities) return false;
    return !!this.track.getCapabilities().torch;
  }

  loop = () => {
    if (!this.running) return;
    const now = performance.now();
    if (this.scanning && now - this.lastLocal >= LOCAL_INTERVAL) {
      this.lastLocal = now;
      if (this.firstFrameReady) this.sampleLocal();
      this.emit();
      if (this.firstFrameReady && this.scanning && now - this.lastScanAt >= SCAN_INTERVAL && !this.scanInFlight) {
        this.lastScanAt = now;
        this.uploadFrame();
      }
    }
    requestAnimationFrame(this.loop);
  };

  sampleLocal() {
    const video = this.video;
    if (!video.videoWidth) return;
    const w = this.work.width;
    const h = Math.round(w * video.videoHeight / video.videoWidth);
    if (h !== this.work.height) {
      this.work.height = h;
      this.resetTracking();
    }
    try {
      this.wctx.drawImage(video, 0, 0, w, h);
    } catch {
      return;
    }
    const data = this.wctx.getImageData(0, 0, w, h).data;
    const gray = new Float32Array(w * h);
    let sum = 0;
    let glareCount = 0;
    let glareX = 0;
    let glareY = 0;
    for (let i = 0, p = 0; i < data.length; i += 4, p += 1) {
      const v = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
      gray[p] = v;
      sum += v;
      if (v >= 249) {
        glareCount += 1;
        glareX += p % w;
        glareY += Math.floor(p / w);
      }
    }
    const mean = sum / gray.length;
    let lapSum = 0;
    let lapSq = 0;
    for (let y = 1; y < h - 1; y += 1) {
      for (let x = 1; x < w - 1; x += 1) {
        const idx = y * w + x;
        const lap = gray[idx - w] + gray[idx + w] + gray[idx - 1] + gray[idx + 1] - 4 * gray[idx];
        lapSum += lap;
        lapSq += lap * lap;
      }
    }
    const n = (w - 2) * (h - 2);
    const lapMean = lapSum / n;
    const sharpness = lapSq / n - lapMean * lapMean;
    let motion = 0;
    if (this.prevGray) {
      let diff = 0;
      for (let i = 0; i < gray.length; i += 3) diff += Math.abs(gray[i] - this.prevGray[i]);
      motion = (diff / (gray.length / 3)) * 1.4;
    }
    const previous = this.prevGray;
    this.prevGray = gray;
    this.metrics = {
      brightness: mean, glare: glareCount / gray.length, sharpness, motion,
      glareX: glareCount ? glareX / glareCount / w : 0.5,
      glareY: glareCount ? glareY / glareCount / h : 0.5,
      roi_valid: false,
    };
    if (this.target && previous) {
      const matched = performance.now() - this.target.time < 4600 &&
        followText(previous, gray, w, h, this.target.box);
      if (matched) {
        this.target.box = matched;
        this.measureTarget();
      } else {
        this.target = null;
      }
    }
    if (!this.target) {
      this.center = this.sample_region([0.23, 0.4, 0.77, 0.6]);
    }
  }

  measureTarget() {
    const local = this.sample_region(this.target.box);
    Object.assign(this.metrics, local);
    if (!local.roi_valid) return;
    const peak = this.target.peak || local.roi_sharpness;
    this.metrics.focusDrop = peak > 85 && local.roi_sharpness < peak * 0.4;
    this.target.peak = Math.max(local.roi_sharpness, peak * 0.97);
  }

  drawTarget(ready) {
    const canvas = this.canvas;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(width * ratio)) canvas.width = Math.round(width * ratio);
    if (canvas.height !== Math.round(height * ratio)) canvas.height = Math.round(height * ratio);
    const context = this.ctx;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    if (!this.target) return;
    const [left, top, right, bottom] = this.previewBox();
    if (right <= 0 || bottom <= 0 || left >= 1 || top >= 1) return;
    context.strokeStyle = ready ? "#43f9c8" : "#ffcd63";
    context.lineWidth = 2;
    context.shadowBlur = 3;
    context.shadowColor = "#001920";
    context.strokeRect(left * width - 4, top * height - 4,
      (right - left) * width + 8, (bottom - top) * height + 8);
  }

  previewBox() {
    const { videoWidth, videoHeight, clientWidth, clientHeight } = this.video;
    const scale = Math.max(clientWidth / videoWidth, clientHeight / videoHeight);
    return this.target.box.map((value, index) => 0.5 + (value - 0.5) * scale *
      (index % 2 ? videoHeight / clientHeight : videoWidth / clientWidth));
  }

  /** 目标区域采样：按归一化 bbox 外扩 6% 邻域统计亮度/高光/清晰度 + 高光质心。 */
  sample_region(bbox) {
    try {
      const w = this.work.width;
      const h = this.work.height;
      const pad = 0.009;
      const x0 = Math.max(0, bbox[0] - pad);
      const y0 = Math.max(0, bbox[1] - pad);
      const x1 = Math.min(1, bbox[2] + pad);
      const y1 = Math.min(1, bbox[3] + pad);
      const px0 = Math.floor(x0 * w);
      const py0 = Math.floor(y0 * h);
      const rw = Math.max(1, Math.ceil(x1 * w) - px0);
      const rh = Math.max(1, Math.ceil(y1 * h) - py0);
      if (rw < 4 || rh < 4) return { roi_valid: false };
      const data = this.wctx.getImageData(px0, py0, rw, rh).data;
      const n = rw * rh;
      let sum = 0;
      let glareCount = 0;
      let gx = 0;
      let gy = 0;
      const gray = new Float32Array(n);
      for (let yy = 0; yy < rh; yy += 1) {
        for (let xx = 0; xx < rw; xx += 1) {
          const i = (yy * rw + xx) * 4;
          const v = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
          gray[yy * rw + xx] = v;
          sum += v;
          if (v >= 249) { glareCount += 1; gx += xx; gy += yy; }
        }
      }
      const mean = sum / n;
      let lapSum = 0;
      let lapSq = 0;
      let cnt = 0;
      for (let yy = 1; yy < rh - 1; yy += 1) {
        for (let xx = 1; xx < rw - 1; xx += 1) {
          const idx = yy * rw + xx;
          const lap = gray[idx - rw] + gray[idx + rw] + gray[idx - 1] + gray[idx + 1] - 4 * gray[idx];
          lapSum += lap;
          lapSq += lap * lap;
          cnt += 1;
        }
      }
      const sharp = cnt > 0 ? lapSq / cnt - (lapSum / cnt) * (lapSum / cnt) : 0;
      return {
        roi_valid: true,
        roi_brightness_mean: mean,
        roi_glare_ratio: glareCount / n,
        roi_sharpness: sharp,
        roi_glare_cx: (px0 + (glareCount ? gx / glareCount : rw / 2)) / w,
        roi_glare_cy: (py0 + (glareCount ? gy / glareCount : rh / 2)) / h,
      };
    } catch {
      return { roi_valid: false };
    }
  }

  /** 抓取上传用帧；返回 { blob, width, height }（width/height 为上传帧尺寸，用于坐标换算）。 */
  frameBlob(maxSide = 900, quality = 0.72) {
    const video = this.video;
    const vw = video.videoWidth;
    const vh = video.videoHeight;
    if (!vw || !vh) return Promise.resolve(null);
    const scale = Math.min(1, maxSide / Math.max(vw, vh));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(vw * scale);
    canvas.height = Math.round(vh * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    const dims = { width: canvas.width, height: canvas.height };
    return new Promise((resolve) => {
      canvas.toBlob((blob) => resolve(blob ? { blob, ...dims } : null), "image/jpeg", quality);
    });
  }

  async uploadFrame() {
    if (!this.firstFrameReady) return; // 首帧未到，不上传空白帧
    const epoch = this.epoch;
    const snapshot = this.prevGray;
    const time = performance.now();
    if (!snapshot || this.item_hint === "screen_on") return;
    this.scanInFlight = true;
    let timer;
    try {
      const shot = await this.frameBlob(900, 0.7);
      if (!shot || !shot.blob || epoch !== this.epoch) return;
      this.lastUploadDims = { width: shot.width, height: shot.height };
      const form = new FormData();
      form.append("mode", this.mode);
      form.append("session", this.session);
      form.append("file", shot.blob, "frame.jpg");
      const controller = new AbortController();
      this.request = controller;
      timer = setTimeout(() => controller.abort(), 9000);
      const response = await fetch("/api/scan/frame", {
        method: "POST", body: form, signal: controller.signal,
        credentials: "same-origin",
        headers: { "X-CSRF-Token": (document.cookie.match(/(?:^|;\s*)rx_csrf=([^;]+)/) || [])[1] || "" },
      });
      clearTimeout(timer);
      if (!response.ok) return;
      const data = await response.json();
      if (!data || data.busy || epoch !== this.epoch || performance.now() - time > 4200) return;
      const { width, height } = this.work;
      const candidates = [data.facts?.best, ...(data.candidates || [])].filter(candidate =>
        candidate?.bbox?.length === 4 && candidate.bbox.every(Number.isFinite) &&
        candidate.ocr_score >= 0.6 && candidate.sn && /\d/.test(candidate.sn) &&
        candidate.heuristic >= 0.5 && new Set(candidate.sn).size >= 4);
      const preferred = candidates.find(candidate => candidate.sn === this.target?.best.sn) || candidates[0];
      const box = preferred && followText(snapshot, this.prevGray, width, height, preferred.bbox, true);
      this.lastScanResult = { ...data, at: time };
      this.target = box ? { best: preferred, box, time } : null;
      this.misses = box ? 0 : this.misses + 1;
      if (box) this.measureTarget();
      this.onScan(data);
      this.emit();
    } catch {
      /* 单帧失败静默：引导不能因为一次网络抖动就中断 */
    } finally {
      clearTimeout(timer);
      this.request = null;
      this.scanInFlight = false;
    }
  }

  resolveHint() {
    if (!this.firstFrameReady) {
      return { code: "starting", level: "warn", title: "正在获取摄像头画面…", sub: "若长时间黑屏，请用系统相机或选择已有照片", icon: "scan", ready: false };
    }
    const m = this.metrics;
    const scan = this.lastScanResult;
    const fresh = scan && performance.now() - scan.at < 5000;
    const facts = fresh ? scan.facts || {} : null;
    const hint = (code, title, sub, ready = false) => ({
      code, title, sub, ready, icon: ready ? "check" : "scan", level: ready ? "ok" : "warn",
    });
    const best = this.target?.best;
    const region = best ? m : this.center;
    const local = region?.roi_valid;
    const light = local ? region.roi_brightness_mean : m.brightness;
    const sharp = local ? region.roi_sharpness : m.sharpness;
    const glare = local ? region.roi_glare_ratio : m.glare;
    if (m.motion > 21) return hint("moving", "先停稳手机", "双肘贴住身体，等画面稳定后再对焦");
    if (light < 48) return hint("dark", "把阴影移出画面", "从侧面补光，别让手机挡住光源");
    if (this.item_hint === "screen_on") return hint("attr", "保留屏幕四角", "倾斜手机避开倒影，检查亮屏内容");
    if (this.mode === "coframe") {
      if (!best || !facts?.coframe_candidates?.present) return hint("overview", "包装和机身并排放", "两处标签朝向镜头，后退到两件都能拍全");
      return hint("both", "检测到两处候选", "确认包装与机身都完整，再按快门", true);
    }
    if (light > 236 && sharp < 100) return hint("exposure", "亮部快看不清了", "关掉补光，稍微斜拍，观察笔画是否恢复");
    if (glare > 0.075 && (glare > m.glare * 1.4 || sharp < 65)) {
      const side = local && best && region.roi_glare_cx < (this.target.box[0] + this.target.box[2]) / 2 ? "左" : "右";
      return hint("glare", best ? "检查号码" + side + "侧的亮斑" : "画面有亮斑", "保持距离，向侧面挪动，直到亮斑离开文字");
    }
    if (best) {
      const [left, top, right, bottom] = this.previewBox();
      const span = right - left;
      if (span > 0.86 || bottom - top > 0.84) return hint("near", "退后一点，留出首尾", "保持整行可见，停稳等相机重新对焦");
      const dx = left + right - 1;
      const dy = top + bottom - 1;
      if (left < 0.02 || right > 0.98 || top < 0.03 || bottom > 0.97 || Math.max(Math.abs(dx), Math.abs(dy)) > 0.54) {
        const direction = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "右" : "左") : (dy > 0 ? "下" : "上");
        return hint("center", "手机向" + direction + "平移", "移动手机，让号码回到画面中央");
      }
      if (facts?.angle === "vertical" || facts?.angle === "rotated") return hint("rotate", "转正文字", "旋转手机，让号码横向排列");
      if (sharp < 44 || m.focusDrop) return hint("blur", "文字变糊了，先别靠近", "慢慢退开一点，看到笔画分开就停");
      if (span < 0.27 && best.char_h < 0.03) return hint("far", "号码占画面太小", "缓慢移近，一旦变糊就退回上个位置");
      if (best.ocr_score < 0.8) return hint("candidate", "字符还不确定", "让镜头正对标签，避开旁边的条码");
      return hint("ready", "保持这个距离", "核对框内是序列号，停稳后拍摄", true);
    }
    if (sharp < 35 && this.mode === "single") return hint("focus", "中央细节不足", "让文字居中，若贴得太近请退后再对焦");
    if (this.misses >= 2) return hint("search", "试试转正标签或换侧光", "避开相邻条码，也可先拍后对照原图录入");
    return this.item_hint === "body_sn"
      ? hint("aim_plate", "对准机身上的 SN 一行", "保持镜头平行，避开手和手机的影子")
      : hint("move_sn", "让包装上的 SN 横向居中", "保留号码两端，避免带入相邻条码");
  }

  emit() {
    const raw = this.resolveHint();
    const hint = this.stabilizeHint(raw);
    this.drawTarget(hint.ready);
    const key = hint.title;
    const payload = { hint, metrics: this.metrics, scan: this.lastScanResult, diagnostics: this.diagnostics() };
    if (key !== this.lastHintKey) {
      this.lastHintKey = key;
      this.onState(payload);
    } else {
      this.onState({ ...payload, quiet: true });
    }
  }

  /** 多帧稳定器：主提示需连续 >= min_support_frames 帧一致才切换，防单帧抖动/快门闪烁。 */
  stabilizeHint(raw) {
    const key = raw.title;
    if (!this.stable_hint || raw.code === "starting" || (this.stable_hint.ready && !raw.ready)) {
      this.stable_hint = raw;
      this.pending_key = key;
      this.pending_count = 0;
      return raw;
    }
    if (key === this.stable_hint.title) {
      this.pending_key = key;
      this.pending_count = 0;
      return this.stable_hint;
    }
    if (key === this.pending_key) {
      this.pending_count += 1;
    } else {
      this.pending_key = key;
      this.pending_count = 1;
    }
    if (this.pending_count >= this.min_support_frames) {
      this.stable_hint = raw;
    }
    return this.stable_hint;
  }

  async captureBlob() {
    if (!this.firstFrameReady) return null; // 首帧未到不得拍摄
    const video = this.video;
    const canvas = document.createElement("canvas");
    const maxSide = 2048;
    const scale = Math.min(1, maxSide / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.94));
  }

  stop() {
    this.resetTracking();
    this.running = false;
    this.firstFrameReady = false;
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
    }
    this.stream = null;
    this.track = null;
    if (this.video) this.video.srcObject = null;
  }
}
