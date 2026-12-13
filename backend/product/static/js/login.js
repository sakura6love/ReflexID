document.getElementById("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const err = document.getElementById("loginErr");
  err.textContent = "";
  const username = document.getElementById("username").value.trim();
  const password = document.getElementById("password").value;
  if (!username || !password) {
    err.textContent = "请输入账号和密码";
    return;
  }
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ username, password }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      err.textContent = data.detail || "登录失败";
      return;
    }
    window.location.href = "/";
  } catch {
    err.textContent = "网络错误，请重试";
  }
});
