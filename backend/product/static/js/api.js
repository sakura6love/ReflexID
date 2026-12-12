const jsonHeaders = { "Content-Type": "application/json" };

async function parse(response) {
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  if (!response.ok) {
    const msg = (data && (data.detail || data.message)) || `请求失败 (${response.status})`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

export const api = {
  get: (path) => fetch(path, { cache: "no-store" }).then(parse),
  post: (path, body) =>
    fetch(path, { method: "POST", headers: jsonHeaders, body: JSON.stringify(body || {}) }).then(parse),
  del: (path) => fetch(path, { method: "DELETE" }).then(parse),
  form: (path, formData) => fetch(path, { method: "POST", body: formData }).then(parse),
};

export function health() {
  return api.get("/api/health");
}
