export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

export function toast(message, kind = "") {
  const layer = $("#toastLayer");
  if (!layer) return;
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.textContent = message;
  layer.appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateY(-6px)";
    node.style.transition = "opacity .25s, transform .25s";
    setTimeout(() => node.remove(), 260);
  }, 2600);
}

export function openSheet(html) {
  const layer = $("#sheetLayer");
  layer.innerHTML = `<div class="sheet">${html}</div>`;
  layer.hidden = false;
  layer.onclick = (event) => {
    if (event.target === layer) closeSheet();
  };
  return layer.querySelector(".sheet");
}

export function closeSheet() {
  const layer = $("#sheetLayer");
  if (!layer) return;
  layer.hidden = true;
  layer.innerHTML = "";
}

export function showLoading(container, lines = 3) {
  container.innerHTML = Array.from({ length: lines })
    .map(() => `<div class="skeleton" style="height:76px;margin-bottom:12px"></div>`)
    .join("");
}

export function relTime(iso) {
  if (!iso) return "";
  const then = new Date(iso.replace(" ", "T"));
  const diff = (Date.now() - then.getTime()) / 1000;
  if (Number.isNaN(diff)) return iso;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${then.getMonth() + 1} 月 ${then.getDate()} 日`;
}

export const icons = {
  arrow: `<svg viewBox="0 0 24 24" fill="none"><path d="M12 5v13M12 18l-6-6M12 18l6-6" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  sun: `<svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="4.2" stroke="currentColor" stroke-width="1.8"/><path d="M12 3v2.2M12 18.8V21M3 12h2.2M18.8 12H21M5.6 5.6l1.6 1.6M16.8 16.8l1.6 1.6M18.4 5.6l-1.6 1.6M7.2 16.8l-1.6 1.6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>`,
  glare: `<svg viewBox="0 0 24 24" fill="none"><path d="M12 3v3M12 18v3M4 12H1M23 12h-3" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><circle cx="12" cy="12" r="4.6" stroke="currentColor" stroke-width="1.8"/><path d="M5.5 5.5L8 8M16 16l2.5 2.5M18.5 5.5L16 8M8 16l-2.5 2.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`,
  hand: `<svg viewBox="0 0 24 24" fill="none"><path d="M8 11V6.8a1.4 1.4 0 0 1 2.8 0V11m0-1.4a1.4 1.4 0 0 1 2.8 0V11m0-.8a1.3 1.3 0 0 1 2.6 0v4.9c0 2.6-1.6 4.6-4.4 4.6-2.3 0-3.6-1-4.6-2.6l-1.7-2.8a1.4 1.4 0 0 1 2.3-1.6L8 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  rotate: `<svg viewBox="0 0 24 24" fill="none"><path d="M20 12a8 8 0 1 1-2.6-5.9" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M20 4v4h-4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  scan: `<svg viewBox="0 0 24 24" fill="none"><path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M7 12h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`,
  check: `<svg viewBox="0 0 24 24" fill="none"><path d="M5 12.6l4.2 4.2L19 7" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  close: `<svg viewBox="0 0 24 24" fill="none"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`,
  bolt: `<svg viewBox="0 0 24 24" fill="none"><path d="M13 3L5 14h5l-1 7 8-11h-5l1-7z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>`,
  list: `<svg viewBox="0 0 24 24" fill="none"><path d="M8 6h12M8 12h12M8 18h12" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="4" cy="6" r="1.3" fill="currentColor"/><circle cx="4" cy="12" r="1.3" fill="currentColor"/><circle cx="4" cy="18" r="1.3" fill="currentColor"/></svg>`,
  more: `<svg viewBox="0 0 24 24" fill="none"><circle cx="5" cy="12" r="1.7" fill="currentColor"/><circle cx="12" cy="12" r="1.7" fill="currentColor"/><circle cx="19" cy="12" r="1.7" fill="currentColor"/></svg>`,
  tick: `<svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.6"/><path d="M8 12.4l2.6 2.6L16 9.4" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>`,
};

export function arrowSvg(angleDeg) {
  return `<span style="display:inline-block;transform:rotate(${angleDeg}deg)">${icons.arrow}</span>`;
}
