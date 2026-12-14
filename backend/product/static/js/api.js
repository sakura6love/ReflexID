const jsonHeaders = { "Content-Type": "application/json" };

async function parse(response) {
  if (response.status === 401) {
    if (!location.pathname.endsWith("/login.html")) location.href = "/static/login.html";
    throw new Error("未登录或会话已过期");
  }
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  if (!response.ok) {
    const msg = (data && (data.detail || data.message)) || `请求失败 (${response.status})`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

function csrfToken() {
  const m = document.cookie.match(/(?:^|;\s*)rx_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}
export { csrfToken };
const csrfHeaders = () => { const t = csrfToken(); return t ? { "X-CSRF-Token": t } : {}; };

export const api = {
  get: (path) => fetch(path, { cache: "no-store", credentials: "same-origin" }).then(parse),
  post: (path, body) =>
    fetch(path, { method: "POST", headers: { ...jsonHeaders, ...csrfHeaders() }, credentials: "same-origin", body: JSON.stringify(body || {}) }).then(parse),
  del: (path) => fetch(path, { method: "DELETE", headers: { ...csrfHeaders() }, credentials: "same-origin" }).then(parse),
  form: (path, formData) => fetch(path, { method: "POST", headers: { ...csrfHeaders() }, credentials: "same-origin", body: formData }).then(parse),
};

export function health() {
  return api.get("/api/health");
}
