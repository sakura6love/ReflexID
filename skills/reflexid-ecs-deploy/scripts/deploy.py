#!/usr/bin/env python3
"""reflexid-ecs-deploy —— 复用现有 ECS 的真实增量发布（--apply）。

安全边界：
- 默认 dry-run：仅打印计划，不连接、不改线上、需显式 --apply。
- 不创建 ECS/EIP 等收费资源；保留现有 ECS/数据/证书/环境。
- SSH 凭据从环境变量 REFLEXID_SSH_* 或本地被忽略文件读取；
- 应用初始账号密码在**服务器端随机生成**并写入 `.env`，**不回显、不进入聊天/日志**。
- 发布前备份应用与数据库；验证失败自动回滚；日志写入 logs/deploy-<ts>.log（脱敏）。

用法：
  python scripts/deploy.py --version <部署版本>            # 只读预演
  python scripts/deploy.py --version <部署版本> --apply     # 真实发布
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shlex
import time

import paramiko

FILE_LIST = [
    "backend/product/app.py",
    "backend/product/db.py",
    "backend/product/auth.py",
    "backend/product/session_cache.py",
    "backend/product/static/css/app.css",
    "backend/product/static/js/app.js",
    "backend/product/static/js/api.js",
    "backend/product/static/js/camera.js",
    "backend/product/static/js/ui.js",
    "backend/product/static/js/login.js",
    "backend/product/static/login.html",
]
REMOTE_APP = "/opt/reflexid/app"
REMOTE_BK = "/opt/reflexid/backups"

BACKUP_SH = r"""
set -e
APP=/opt/reflexid/app
BK=/opt/reflexid/backups
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p "$BK"
APPTAR="$BK/app-${TS}-predeploy.tar.gz"
DBBK="$BK/reflexid-db-${TS}.db"
tar czf "$APPTAR" -C /opt/reflexid app
DBF="$APP/data/reflexid.db"; [ -f "$DBF" ] || DBF="/opt/reflexid/data/reflexid.db"
if [ -f "$DBF" ]; then cp "$DBF" "$DBBK"; echo "DB_SRC=$DBF"; fi
echo "BACKUP_APP=$APPTAR"
echo "BACKUP_DB=$DBBK"
sha256sum "$APPTAR"
"""

ENV_RESTART_SH = r"""
set -e
APP=/opt/reflexid/app
cd "$APP"
upsert() { k="$1"; v="$2"; if grep -q "^${k}=" .env; then sed -i "s#^${k}=.*#${k}=${v}#" .env; else echo "${k}=${v}" >> .env; fi; }
grep -q '^ADMIN_USERNAME=' .env || upsert ADMIN_USERNAME admin
grep -q '^ADMIN_PASSWORD=' .env || upsert ADMIN_PASSWORD "$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 20)"
grep -q '^COURIER_USERNAME=' .env || upsert COURIER_USERNAME courier
grep -q '^COURIER_PASSWORD=' .env || upsert COURIER_PASSWORD "$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 20)"
upsert SESSION_TTL_SECONDS 28800
upsert COOKIE_SECURE 0
upsert REFLEXID_DEPLOY_VERSION __VERSION__
echo "ENV_UPDATED (账号密码已在服务器端生成写入 .env，未回显)"
find backend/product -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true
systemctl daemon-reload
systemctl restart reflexid
sleep 6
nginx -t
systemctl reload nginx
echo "RESTARTED"
"""

VERIFY_SH = r"""
cd /opt/reflexid/app
eg() { grep "^$1=" .env | head -1 | cut -d= -f2-; }
AU=$(eg ADMIN_USERNAME); AP=$(eg ADMIN_PASSWORD); CU=$(eg COURIER_USERNAME); CP=$(eg COURIER_PASSWORD)
BASE=http://127.0.0.1:8000
echo "HEALTH=$(curl -s $BASE/api/health)"
echo "READY_CODE=$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/ready)"
echo "TASKS_NOAUTH=$(curl -s -o /dev/null -w '%{http_code}' $BASE/api/tasks)"
AC=$(mktemp)
echo "ADMIN_LOGIN=$(curl -s -o /dev/null -w '%{http_code}' -c "$AC" -H 'Content-Type: application/json' -d "{\"username\":\"$AU\",\"password\":\"$AP\"}" $BASE/api/auth/login)"
echo "ADMIN_ME=$(curl -s -b "$AC" $BASE/api/auth/me)"
echo "ADMIN_TASKS_CODE=$(curl -s -o /dev/null -w '%{http_code}' -b "$AC" $BASE/api/tasks)"
CC=$(mktemp)
echo "COURIER_LOGIN=$(curl -s -o /dev/null -w '%{http_code}' -c "$CC" -H 'Content-Type: application/json' -d "{\"username\":\"$CU\",\"password\":\"$CP\"}" $BASE/api/auth/login)"
echo "COURIER_ME=$(curl -s -b "$CC" $BASE/api/auth/me)"
echo "COURIER_TASKS=$(curl -s -b "$CC" $BASE/api/tasks)"
echo "LOGOUT=$(curl -s -o /dev/null -w '%{http_code}' -b "$AC" -X POST $BASE/api/auth/logout)"
echo "ME_AFTER_LOGOUT=$(curl -s -o /dev/null -w '%{http_code}' -b "$AC" $BASE/api/auth/me)"
echo "LOGIN_PAGE=$(curl -s -o /dev/null -w '%{http_code}' $BASE/static/login.html)"
echo "ROOT_VERSION=$(curl -s $BASE/ | grep -oE 'app\.(css|js)\?v=[^"'\'' ]*' | head -2 | tr '\n' ' ')"
echo "CAMERA_FIRSTFRAME=$(curl -s $BASE/static/js/camera.js | grep -c firstFrameReady)"
echo "APPJS_AUTHME=$(curl -s $BASE/static/js/app.js | grep -c '/api/auth/me')"
rm -f "$AC" "$CC"
echo "VERIFY_DONE"
"""

ROLLBACK_SH = r"""
set -e
APP=/opt/reflexid/app
systemctl stop reflexid
tar xzf __APPTAR__ -C /opt/reflexid
if [ -f __DBBK__ ] && [ -s __DBBK__ ]; then
  DBF="$APP/data/reflexid.db"; [ -f "$DBF" ] || DBF="/opt/reflexid/data/reflexid.db"; cp __DBBK__ "$DBF"
fi
systemctl daemon-reload
systemctl start reflexid
sleep 5
echo "ROLLBACK_HEALTH=$(curl -s http://127.0.0.1:8000/api/health)"
"""


def _ssh_password(repo: pathlib.Path) -> str | None:
    pw = os.environ.get("REFLEXID_SSH_PASS")
    if pw:
        return pw
    p = repo / ".codeartsdoer" / ".ssh_pass"
    if p.exists():
        return p.read_text(encoding="utf-8").strip()
    return None


def _run(client, script: str) -> tuple[int, str, str]:
    stdin, stdout, stderr = client.exec_command("bash -lc " + shlex.quote(script), timeout=300)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    rc = stdout.channel.recv_exit_status()
    return rc, out, err


def main() -> int:
    ap = argparse.ArgumentParser(description="ReflexID 现有 ECS 增量发布")
    ap.add_argument("--repo", default=os.getcwd())
    ap.add_argument("--version", required=True, help="写��� REFLEXID_DEPLOY_VERSION 的版本串")
    ap.add_argument("--apply", action="store_true", help="真实执行（默认只读预演）")
    args = ap.parse_args()
    repo = pathlib.Path(args.repo).resolve()

    print("== reflexid-ecs-deploy 增量发布 ==")
    print(f"目标版本: {args.version}  模式: {'APPLY(真实)' if args.apply else 'DRY-RUN(预演)'}")
    print("将同步文件:", len(FILE_LIST))
    for f in FILE_LIST:
        ok = (repo / f).exists()
        print(f"  - {f}  {'OK' if ok else 'MISSING!'}")
    print("发布步骤: 备份应用+DB → 同步代码 → 写 .env(账号/版本) → 自动迁移 → 重启 → 验证 → 失败回滚")
    print("安全: 不创建收费资源; 初始账号密码服务器端生成不回显; 日志脱敏")
    if not args.apply:
        print("\n[DRY-RUN] 未连接服务器、未改线上。加 --apply 才真实发布。")
        return 0

    host = os.environ.get("REFLEXID_SSH_HOST", "1.95.160.239")
    user = os.environ.get("REFLEXID_SSH_USER", "root")
    port = int(os.environ.get("REFLEXID_SSH_PORT", "22"))
    pw = _ssh_password(repo)
    if not pw:
        print("ERROR: 未找到 SSH 凭据（REFLEXID_SSH_PASS 或 .codeartsdoer/.ssh_pass）")
        return 2

    log_dir = repo / "logs"
    log_dir.mkdir(exist_ok=True)
    log_path = log_dir / f"deploy-{time.strftime('%Y%m%d-%H%M%S')}.log"
    log_lines: list[str] = []

    def log(s: str) -> None:
        print(s)
        log_lines.append(s)

    log(f"# deploy {args.version} @ {time.strftime('%Y-%m-%d %H:%M:%S')}")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, port=port, username=user, password=pw, timeout=30,
                   banner_timeout=30, auth_timeout=30)
    apptar = dbbk = ""
    try:
        rc, out, err = _run(client, BACKUP_SH)
        log("=== BACKUP ===\n" + out + (("\n[stderr] " + err) if err.strip() else ""))
        if rc != 0:
            log("BACKUP_FAILED rc=%d" % rc)
            return 1
        for line in out.splitlines():
            if line.startswith("BACKUP_APP="):
                apptar = line.split("=", 1)[1]
            elif line.startswith("BACKUP_DB="):
                dbbk = line.split("=", 1)[1]
        log(f"apptar={apptar} dbbk={dbbk}")

        sftp = paramiko.SFTPClient.from_transport(client.get_transport())
        try:
            for f in FILE_LIST:
                local = str(repo / f)
                remote = f"{REMOTE_APP}/{f}"
                sftp.put(local, remote)
                log(f"PUT_OK {remote} {sftp.stat(remote).st_size}")
        finally:
            sftp.close()

        rc, out, err = _run(client, ENV_RESTART_SH.replace("__VERSION__", args.version))
        log("=== ENV+RESTART ===\n" + out + (("\n[stderr] " + err) if err.strip() else ""))
        if rc != 0:
            raise RuntimeError("env/restart failed rc=%d" % rc)

        rc, out, err = _run(client, VERIFY_SH)
        log("=== VERIFY ===\n" + out + (("\n[stderr] " + err) if err.strip() else ""))
        checks = {
            "TASKS_NOAUTH=401": "TASKS_NOAUTH=401" in out,
            "ADMIN_LOGIN=200": "ADMIN_LOGIN=200" in out,
            "COURIER_LOGIN=200": "COURIER_LOGIN=200" in out,
            "ME_AFTER_LOGOUT=401": "ME_AFTER_LOGOUT=401" in out,
            "LOGIN_PAGE=200": "LOGIN_PAGE=200" in out,
            "health_version": f'"version": "{args.version}"' in out or f'"version":"{args.version}"' in out,
        }
        log("CHECKS: " + repr(checks))
        if not all(checks.values()):
            raise RuntimeError("verify checks failed: " + repr(checks))
        log("DEPLOY_SUCCESS version=%s" % args.version)
        return 0
    except Exception as exc:  # noqa: BLE001
        log("DEPLOY_ERROR: %s" % exc)
        if apptar and dbbk:
            log("=== ROLLBACK ===")
            rbs = ROLLBACK_SH.replace("__APPTAR__", apptar).replace("__DBBK__", dbbk)
            rc, out, err = _run(client, rbs)
            log(out + (("\n[stderr] " + err) if err.strip() else ""))
            log("ROLLBACK_DONE rc=%d" % rc)
        return 1
    finally:
        client.close()
        log_path.write_text("\n".join(log_lines), encoding="utf-8")
        print(f"\n[日志] {log_path}")


if __name__ == "__main__":
    raise SystemExit(main())
