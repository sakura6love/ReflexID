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
    this.lastScanAt = 0;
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
  setScanning(on) { this.scanning = on; }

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
    if (now - this.lastLocal >= LOCAL_INTERVAL) {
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
    const h = this.work.height;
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
    this.prevGray = gray;
    this.metrics = {
      brightness: mean, glare: glareCount / gray.length, sharpness, motion,
      glareX: glareCount ? glareX / glareCount / w : 0.5,
      glareY: glareCount ? glareY / glareCount / h : 0.5,
      roi_valid: false,
    };
    // 目标区域（SN 及邻域）采样：仅当存在新鲜的最佳候选时计算，供引导判定“目标区”质量
    const scan = this.lastScanResult;
    if (scan && scan.facts && scan.facts.best && scan.facts.best.bbox
        && performance.now() - scan.at < 5000) {
      Object.assign(this.metrics, this.sample_region(scan.facts.best.bbox));
    }
  }

  /** 目标区域采样：按归一化 bbox 外扩 6% 邻域统计亮度/高光/清晰度 + 高光质心。 */
  sample_region(bbox) {
    try {
      const w = this.work.width;
      const h = this.work.height;
      const pad = 0.06;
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
    this.scanInFlight = true;
    try {
      const shot = await this.frameBlob(900, 0.7);
      if (!shot || !shot.blob) return;
      this.lastUploadDims = { width: shot.width, height: shot.height };
      const form = new FormData();
      form.append("mode", this.mode);
      form.append("session", this.session);
      form.append("file", shot.blob, "frame.jpg");
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 9000);
      const response = await fetch("/api/scan/frame", {
        method: "POST", body: form, signal: controller.signal,
      });
      clearTimeout(timer);
      if (!response.ok) return;
      const data = await response.json();
      if (!data || data.busy) return;
      this.lastScanResult = { ...data, at: performance.now() };
      this.drawBoxes(data.detections || [], data.facts || {});
      this.onScan(data);
      this.emit();
    } catch {
      /* 单帧失败静默：引导不能因为一次网络抖动就中断 */
    } finally {
      this.scanInFlight = false;
    }
  }

  drawBoxes(detections, facts) {
    const canvas = this.canvas;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const vw = this.video.videoWidth || 4;
    const vh = this.video.videoHeight || 3;
    // det 坐标基于「上传帧」(lastUploadDims)，先换算回原始视频分辨率，再套 object-fit: cover。
    const up = this.lastUploadDims || { width: vw, height: vh };
    const toVideoX = vw / Math.max(up.width, 1);
    const toVideoY = vh / Math.max(up.height, 1);
    const cover = Math.max(rect.width / vw, rect.height / vh);
    const offX = (rect.width - vw * cover) / 2;
    const offY = (rect.height - vh * cover) / 2;

    const bestSn = (facts && facts.best && facts.best.sn) || null;
    for (const det of detections) {
      const quad = det.quad || [];
      if (quad.length < 4) continue;
      const isSn = bestSn && String(det.text || "").toUpperCase().includes(bestSn.slice(0, 4));
      ctx.beginPath();
      quad.forEach(([x, y], index) => {
        const px = offX + x * toVideoX * cover;
        const py = offY + y * toVideoY * cover;
        if (index === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.closePath();
      ctx.strokeStyle = isSn ? "rgba(53,224,196,.95)" : "rgba(255,255,255,.42)";
      ctx.lineWidth = isSn ? 2.4 : 1.2;
      ctx.stroke();
      if (isSn) {
        ctx.fillStyle = "rgba(53,224,196,.12)";
        ctx.fill();
      }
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
    const best = facts && facts.best ? facts.best : null;

    // ---------- 未定位目标：只给寻靶/避光提示，禁止用全图高光断言“遮挡文字” ----------
    if (!best) {
      if (m.brightness < 46) {
        return { code: "dark", level: "bad", title: "光线不足", sub: "打开补光或换个有光的位置", icon: "sun", ready: false };
      }
      if (m.glare > 0.09) {
        return { code: "bright_area", level: "warn", title: "画面亮区较多，请避开强光", sub: "调整角度，减少强光直射", icon: "glare", ready: false };
      }
      const isPlate = this.mode !== "coframe" && /机|铭牌|机身/.test(this.item_hint || "");
      if (isPlate) {
        return { code: "aim_plate", level: "warn", title: "请对准机身铭牌", sub: "让铭牌字符进入取景框", icon: "scan", ready: false };
      }
      return { code: "move_sn", level: "warn", title: "请将包装序列号移入框内", sub: "让 SN 占宽 1/3 以上", icon: "scan", ready: false };
    }

    // ---------- 已定位目标：优先按目标区域（ROI）质量判定 ----------
    const roiOk = !!m.roi_valid;
    if (roiOk && m.roi_glare_ratio > 0.075 && this._glare_overlaps_target(m, best)) {
      return { code: "glare", level: "warn", title: "目标区反光较强", sub: "轻微改变拍摄角度或避开光源", icon: "glare", ready: false };
    }
    if (roiOk && m.roi_brightness_mean < 46) {
      return { code: "dark", level: "warn", title: "目标区域偏暗", sub: "开补光或靠近光源", icon: "sun", ready: false };
    }
    if (facts.issues && facts.issues.includes("too_small")) {
      return { code: "far", level: "warn", title: "字太小了", sub: "向标签靠近，让 SN 占满取景框", icon: "scan", ready: false };
    }
    if (facts.issues && facts.issues.includes("off_center")) {
      const bbox = best.bbox || [0.3, 0.4, 0.7, 0.6];
      const dx = (bbox[0] + bbox[2]) / 2 - 0.5;
      const dy = (bbox[1] + bbox[3]) / 2 - 0.5;
      const angle = facts.angle;
      const tooSmall = Math.abs(dx) < 0.06 && Math.abs(dy) < 0.06;
      if (tooSmall || (angle !== "horizontal" && angle !== "vertical")) {
        return { code: "tilt_adjust", level: "warn", title: "轻微改变拍摄角度", sub: "稳住手机，对准 SN", icon: "hand", ready: false };
      }
      if (angle === "horizontal") {
        const right = dx > 0;
        return { code: "center", level: "warn", title: right ? "向右移动手机" : "向左移动手机", sub: "让 SN 居中", icon: "arrow", arrow: right ? 90 : 270, sn: best.sn, ready: false };
      }
      const down = dy > 0;
      return { code: "center", level: "warn", title: down ? "向下移动手机" : "向上移动手机", sub: "让 SN 居中", icon: "arrow", arrow: down ? 180 : 0, sn: best.sn, ready: false };
    }
    if (facts.angle === "vertical" || facts.angle === "rotated") {
      return { code: "rotate", level: "warn", title: "SN 是竖排的", sub: "把手机转成与文字同一方向", icon: "rotate", sn: best.sn, ready: false };
    }

    // ---------- 可拍摄（armed）收敛：仅候选满足条件才 ready ----------
    if (this._armed_ready(m, facts, best)) {
      return { code: "ready", level: "ok", title: "SN 已锁定", sub: "保持稳定，按快门", icon: "check", ready: true, sn: best.sn };
    }
    if (this.mode === "coframe" && !(facts.coframe_candidates && facts.coframe_candidates.present)) {
      return { code: "wait_other", level: "warn", title: "等待另一处 SN", sub: "后退让包装与机身同时入镜", icon: "scan", sn: best.sn, ready: false };
    }
    return { code: "candidate", level: "warn", title: "发现 SN 候选", sub: "保持稳定", icon: "scan", sn: best.sn, ready: false };
  }

  /** 目标区高光是否与目标重叠：ROI 采样已限定在目标邻域，质心明显偏离目标中心视为外部强光。 */
  _glare_overlaps_target(m, best) {
    const bbox = best.bbox || [0.3, 0.4, 0.7, 0.6];
    const cx = (bbox[0] + bbox[2]) / 2;
    const cy = (bbox[1] + bbox[3]) / 2;
    const dist = Math.hypot((m.roi_glare_cx || cx) - cx, (m.roi_glare_cy || cy) - cy);
    return dist < 0.35;
  }

  /** armed 收敛条件：候选存在 + 覆盖率/得分达标 + 无阻塞问题 + 方向非竖排 + 目标区质量合格。 */
  _armed_ready(m, facts, best) {
    if (!best) return false;
    const coverage = Number(best.coverage ?? best.char_h ?? 0);
    const score = Number(best.score ?? best.ocr_score ?? 0);
    if (coverage && coverage < 0.026) return false;
    if (score && score < 0.3) return false;
    if (facts.issues && (facts.issues.includes("too_small") || facts.issues.includes("off_center"))) return false;
    if (facts.angle === "vertical" || facts.angle === "rotated") return false;
    if (m.roi_valid) {
      if (m.roi_brightness_mean < 46) return false;
      if (m.roi_glare_ratio > 0.09) return false;
    }
    if (this.mode === "coframe" && !(facts.coframe_candidates && facts.coframe_candidates.present)) return false;
    return true;
  }

  emit() {
    const raw = this.resolveHint();
    const hint = this.stabilizeHint(raw);
    const key = `${hint.code}|${hint.sn || ""}`;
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
    const key = `${raw.code}|${raw.sn || ""}`;
    if (!this.stable_hint || raw.code === "starting") {
      this.stable_hint = raw;
      this.pending_key = key;
      this.pending_count = 0;
      return raw;
    }
    if (key === `${this.stable_hint.code}|${this.stable_hint.sn || ""}`) {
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