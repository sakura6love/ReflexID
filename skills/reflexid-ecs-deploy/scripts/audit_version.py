#!/usr/bin/env python3
"""线上版本只读核对（T11）：比对线上与本地关键文件 md5 + 元素存在性，产出 VersionAudit。

- 默认纯本地只读；`--ssh` 时仅只读读取线上（curl/grep/md5sum），不写、不重启、不发布。
- conclusion ∈ {无需重复发布, 存在待发布变更, 未验证}。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shlex
import time

import paramiko

REMOTE_APP = "/opt/reflexid/app"
KEY_FILES = [
    "backend/product/app.py",
    "backend/product/session_cache.py",
    "backend/product/static/js/app.js",
    "backend/product/static/js/camera.js",
    "backend/product/static/css/app.css",
    "backend/product/static/login.html",
]

REMOTE_AUDIT_SH = r"""
APP=/opt/reflexid/app
cd "$APP"
echo "HEALTH=$(curl -s http://127.0.0.1:8000/api/health)"
echo "TASKS_NOAUTH=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/api/tasks)"
[ -f backend/product/static/login.html ] && echo "LOGIN_HTML=1" || echo "LOGIN_HTML=0"
[ -f backend/product/auth.py ] && echo "AUTH_PY=1" || echo "AUTH_PY=0"
echo "HAS_CAPTURE_MORE=$(grep -c 'capture-more' backend/product/static/js/app.js)"
echo "HAS_AUTHME=$(grep -c '/api/auth/me' backend/product/static/js/app.js)"
echo "HAS_FIRSTFRAME=$(grep -c 'firstFrameReady' backend/product/static/js/camera.js)"
echo "HAS_CAM_STAGE=$(grep -c 'cam-stage' backend/product/static/css/app.css)"
for f in backend/product/app.py backend/product/session_cache.py backend/product/static/js/app.js backend/product/static/js/camera.js backend/product/static/css/app.css backend/product/static/login.html; do
  if [ -f "$f" ]; then echo "MD5 $f $(md5sum "$f" | cut -d' ' -f1)"; fi
done
echo "AUDIT_DONE"
"""


def _md5(path: pathlib.Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _ssh_password(repo: pathlib.Path) -> str | None:
    pw = os.environ.get("REFLEXID_SSH_PASS")
    if pw:
        return pw
    p = repo / ".codeartsdoer" / ".ssh_pass"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="线上版本只读核对")
    ap.add_argument("--repo", default=os.getcwd())
    ap.add_argument("--ssh", action="store_true", help="只读读取线上比对")
    args = ap.parse_args()
    repo = pathlib.Path(args.repo).resolve()

    local_md5 = {}
    for f in KEY_FILES:
        p = repo / f
        local_md5[f] = _md5(p) if p.exists() else None

    audit = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "online_version": None,
             "feature_checks": {}, "md5_compare": {}, "diff_list": [], "evidence": {},
             "conclusion": "未验证"}
    if not args.ssh:
        audit["conclusion"] = "未验证"
        audit["evidence"]["note"] = "未使用 --ssh，仅本地；未读取线上"
        print(json.dumps(audit, ensure_ascii=False, indent=2))
        return

    pw = _ssh_password(repo)
    if not pw:
        audit["evidence"]["error"] = "无 SSH 凭据"
        print(json.dumps(audit, ensure_ascii=False, indent=2))
        return
    host = os.environ.get("REFLEXID_SSH_HOST", "1.95.160.239")
    user = os.environ.get("REFLEXID_SSH_USER", "root")
    port = int(os.environ.get("REFLEXID_SSH_PORT", "22"))
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(host, port=port, username=user, password=pw, timeout=30,
                       banner_timeout=30, auth_timeout=30)
        stdin, stdout, stderr = client.exec_command("bash -lc " + shlex.quote(REMOTE_AUDIT_SH), timeout=120)
        out = stdout.read().decode("utf-8", "replace")
        stdout.channel.recv_exit_status()
    except Exception as exc:  # noqa: BLE001
        audit["evidence"]["error"] = type(exc).__name__
        print(json.dumps(audit, ensure_ascii=False, indent=2))
        return
    finally:
        client.close()

    kv = {}
    remote_md5 = {}
    for line in out.splitlines():
        if line.startswith("MD5 "):
            _, f, h = line.split(" ", 2)
            remote_md5[f] = h
        elif "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    audit["evidence"]["remote"] = kv
    health = kv.get("HEALTH", "")
    if '"version"' in health:
        try:
            audit["online_version"] = json.loads(health).get("version")
        except Exception:  # noqa: BLE001
            pass

    capture_ui_online = (int(kv.get("HAS_CAPTURE_MORE", "0")) > 0 and int(kv.get("HAS_CAM_STAGE", "0")) > 0
                         and int(kv.get("HAS_FIRSTFRAME", "0")) > 0)
    auth_online = (kv.get("LOGIN_HTML") == "1" and kv.get("AUTH_PY") == "1"
                   and int(kv.get("HAS_AUTHME", "0")) > 0 and kv.get("TASKS_NOAUTH") == "401")
    audit["feature_checks"] = {"拍摄界面优化_online": capture_ui_online, "鉴权功能_online": auth_online}

    for f in KEY_FILES:
        r = remote_md5.get(f)
        l = local_md5.get(f)
        same = bool(r and l and r == l)
        audit["md5_compare"][f] = {"remote": r, "local": l, "same": same}
        if r is not None and l is not None and r != l:
            audit["diff_list"].append(f)

    if capture_ui_online and auth_online and not audit["diff_list"]:
        audit["conclusion"] = "无需重复发布"
    elif capture_ui_online and auth_online and audit["diff_list"]:
        audit["conclusion"] = "存在待发布变更"
    else:
        audit["conclusion"] = "未验证"

    print(json.dumps(audit, ensure_ascii=False, indent=2))
    try:
        (repo / "logs").mkdir(exist_ok=True)
        (repo / "logs" / f"audit-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()
