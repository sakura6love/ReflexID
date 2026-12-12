/**
 * 实时采集引导引擎。
 *
 * 分工：
 *  - 本地（每 140ms）：亮度 / 反光 / 清晰度 / 抖动 —— 低延迟，纯 JS，不需要网络。
 *  - 云端（每 2.2s 一帧）：SN 候选、包围盒、方向、是否两处同框 —— 2 vCPU 上单次约 1-2s。
 *
 * 引导状态机优先级：光线 → 反光 → 稳定 → 找不到 SN → 太小 → 偏离 → 方向 → 就绪。
 * 每次只给一条可执行建议，避免"一次说五个问题"等于没说。
 */

const WORK_W = 256;
const SCAN_INTERVAL = 2200;
const LOCAL_INTERVAL = 140;

export class CameraError extends Error {
  constructor(kind, message) {
    super(message);
    this.kind = kind; // insecure | denied | unsupported | unknown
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
    this.metrics = { brightness: 0, glare: 0, sharpness: 0, motion: 0, glareX: 0.5, glareY: 0.5 };
    this.running = false;
    this.lastHintKey = "";
    this.stableSince = 0;
  }

  async start() {
    if (!cameraSupported()) {
      throw new CameraError("unsupported", "当前浏览器不支持摄像头调用");
    }
    if (!isSecure()) {
      throw new CameraError("insecure", "摄像头需要 HTTPS 或 localhost");
    }
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1440 },
        },
        audio: false,
      });
    } catch (error) {
      const denied = error && (error.name === "NotAllowedError" || error.name === "SecurityError");
      throw new CameraError(denied ? "denied" : "unknown", denied ? "摄像头权限被拒绝" : "无法打开摄像头");
    }
    this.video.srcObject = this.stream;
    this.video.setAttribute("playsinline", "");
    this.video.muted = true;
    await this.video.play().catch(() => {});
    this.track = this.stream.getVideoTracks()[0] || null;
    this.running = true;
    this.loop();
    return this;
  }

  setMode(mode) {
    this.mode = mode;
  }

  setScanning(on) {
    this.scanning = on;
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
      this.sampleLocal();
      this.emit();
      if (this.scanning && now - this.lastScanAt >= SCAN_INTERVAL && !this.scanInFlight) {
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

    // Laplacian 方差（清晰度）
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
      brightness: mean,
      glare: glareCount / gray.length,
      sharpness,
      motion,
      glareX: glareCount ? glareX / glareCount / w : 0.5,
      glareY: glareCount ? glareY / glareCount / h : 0.5,
    };
  }

  frameBlob(maxSide = 900, quality = 0.72) {
    const video = this.video;
    const vw = video.videoWidth;
    const vh = video.videoHeight;
    if (!vw) return Promise.resolve(null);
    const scale = Math.min(1, maxSide / Math.max(vw, vh));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(vw * scale);
    canvas.height = Math.round(vh * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
  }

  async uploadFrame() {
    this.scanInFlight = true;
    try {
      const blob = await this.frameBlob(900, 0.7);
      if (!blob) return;
      const form = new FormData();
      form.append("mode", this.mode);
      form.append("session", this.session);
      form.append("file", blob, "frame.jpg");
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 9000);
      const response = await fetch("/api/scan/frame", {
        method: "POST",
        body: form,
        signal: controller.signal,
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
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);

    const vw = this.video.videoWidth || 4;
    const vh = this.video.videoHeight || 3;
    // object-fit: cover 的映射
    const scale = Math.max(rect.width / vw, rect.height / vh);
    const offX = (rect.width - vw * scale) / 2;
    const offY = (rect.height - vh * scale) / 2;

    const bestSn = (facts && facts.best && facts.best.sn) || null;
    for (const det of detections) {
      const quad = det.quad || [];
      if (quad.length < 4) continue;
      const isSn = bestSn && String(det.text || "").toUpperCase().includes(bestSn.slice(0, 4));
      ctx.beginPath();
      quad.forEach(([x, y], index) => {
        const px = offX + x * scale;
        const py = offY + y * scale;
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
    const m = this.metrics;
    const scan = this.lastScanResult;
    const fresh = scan && performance.now() - scan.at < 5000;
    const facts = fresh ? scan.facts || {} : null;

    if (m.brightness < 46) {
      return { code: "dark", level: "bad", title: "光线不足", sub: "打开补光或换个有光的位置", icon: "sun" };
    }
    if (m.glare > 0.075) {
      const dir = m.glareX > 0.55 ? "left" : m.glareX < 0.45 ? "right" : "down";
      return {
        code: "glare",
        level: "bad",
        title: "高光反射挡住了字",
        sub: dir === "left" ? "把手机向左移，避开反光" : dir === "right" ? "把手机向右移，避开反光" : "略微抬高手机，避开反光",
        icon: "glare",
        arrow: dir === "left" ? 270 : dir === "right" ? 90 : 180,
      };
    }
    if (m.motion > 26 || m.sharpness < 18) {
      return { code: "blur", level: "warn", title: "画面在抖", sub: "稳住手腕，或把手机靠在平面上", icon: "hand" };
    }
    if (!facts) {
      return { code: "warming", level: "warn", title: "正在识别…", sub: "把 SN 那一行放进取景框", icon: "scan" };
    }
    if (this.mode === "coframe" && facts.both_found) {
      return { code: "ready", level: "ok", title: "两处 SN 都在画面里", sub: "可以拍摄，保持不动", icon: "check", ready: true };
    }
    if (facts.issues && facts.issues.includes("too_small")) {
      return { code: "far", level: "warn", title: "字太小了", sub: "向标签靠近，让 SN 占满取景框", icon: "scan", arrow: 180 };
    }
    if (facts.issues && facts.issues.includes("off_center") && facts.best) {
      const [x0, y0, x1, y1] = facts.best.bbox;
      const cx = (x0 + x1) / 2;
      const cy = (y0 + y1) / 2;
      const dx = cx - 0.5;
      const dy = cy - 0.5;
      const angle = (Math.atan2(dy, dx) * 180) / Math.PI + 90;
      const horizontal = Math.abs(dx) > Math.abs(dy);
      return {
        code: "center",
        level: "warn",
        title: "往箭头方向移动手机",
        sub: horizontal ? (dx > 0 ? "SN 在右侧，向右移动" : "SN 在左侧，向左移动") : dy > 0 ? "SN 偏下，向下移动" : "SN 偏上，向上移动",
        icon: "arrow",
        arrow: Math.round(angle),
        sn: facts.best.sn,
      };
    }
    if (facts.angle === "vertical" || facts.angle === "rotated") {
      return { code: "rotate", level: "warn", title: "SN 是竖排的", sub: "把手机转成与文字同一方向", icon: "rotate", sn: facts.best && facts.best.sn };
    }
    if (facts.best) {
      return {
        code: "ready",
        level: "ok",
        title: "SN 已锁定",
        sub: "保持稳定，按快门",
        icon: "check",
        ready: true,
        sn: facts.best.sn,
      };
    }
    return { code: "searching", level: "warn", title: facts.message || "寻找 SN…", sub: "只让 SN 那一行进入取景框", icon: "scan" };
  }

  emit() {
    const hint = this.resolveHint();
    const key = `${hint.code}|${hint.sn || ""}`;
    if (key !== this.lastHintKey) {
      this.lastHintKey = key;
      this.onState({ hint, metrics: this.metrics, scan: this.lastScanResult });
    } else {
      this.onState({ hint, metrics: this.metrics, scan: this.lastScanResult, quiet: true });
    }
  }

  async captureBlob() {
    const video = this.video;
    const canvas = document.createElement("canvas");
    // 手机上 videoWidth 常是 1920 以上；原样上传在 2C4G 机器上要 10 秒以上。
    // 按长边 2048 压缩：SN 字符仍然远大于识别所需的最小笔画宽度，但传输与解码快一个量级。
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
    if (this.stream) {
      this.stream.getTracks().forEach((track) => track.stop());
    }
    this.stream = null;
    this.track = null;
    if (this.video) this.video.srcObject = null;
  }
}
