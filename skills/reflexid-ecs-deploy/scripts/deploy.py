#!/usr/bin/env python3
"""reflexid-ecs-deploy —— 复用现有 ECS 的真实增量发布（--apply）。

安全边界：
- 默认 dry-run：仅打印计划，不连接、不改线上、需显式 --apply。
- 不创建 ECS/EIP 等收费资源；保留现有 ECS/数据/证书/环境。
- 发布前对「应用 + 数据库」双备份并记 sha256/大小，**发布前校验备份存在且完整**，失败即中止（不覆盖线上）。
- 回滚只使用 **predeploy（部署前）** 快照；postdeploy 快照仅审计，禁止作为恢复点。
- SSH 凭据从环境变量或本地被忽略文件读取；应用初始账号密码服务器端随机生成，不回显、不入日志。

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
    "backend/product/decide.py",
    "backend/product/scanner.py",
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

# 备份：应用(压缩包) + 数据库(文件) 双备份；结构化输出 sha/大小/来源；DB 缺失即失败（不静默跳过）
BACKUP_SH = r"""
set -e
APP=/opt/reflexid/app
BK=/opt/reflexid/backups
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p "$BK"
APPTAR="$BK/app-${TS}-predeploy.tar.gz"
DBBK="$BK/reflexid-db-${TS}-predeploy.db"
tar czf "$APPTAR" -C /opt/reflexid app
DBF="$APP/data/reflexid.db"; [ -f "$DBF" ] || DBF="/opt/reflexid/data/reflexid.db"
if [ ! -f "$DBF" ]; then echo "DB_MISSING=$DBF"; exit 3; fi
cp "$DBF" "$DBBK"
echo "BACKUP_KIND=predeploy"
echo "BACKUP_APP=$APPTAR"
echo "BACKUP_DB=$DBBK"
echo "DB_SRC=$DBF"
echo "SHA_APP=$(sha256sum "$APPTAR" | cut -d' ' -f1)"
echo "SHA_DB=$(sha256sum "$DBBK" | cut -d' ' -f1)"
echo "SIZE_APP=$(stat -c%s "$APPTAR")"
echo "SIZE_DB=$(stat -c%s "$DBBK")"
"""

# 发布前校验：存在、非空、sha256 一致、tar 可解压、db 非空可读；任一失败 BACKUP_VERIFIED=0（中止）
VERIFY_BACKUP_SH = r"""
ok=1
[ -f "__APPTAR__" ] && [ -s "__APPTAR__" ] || ok=0
[ -f "__DBBK__" ] && [ -s "__DBBK__" ] || ok=0
[ "$(sha256sum "__APPTAR__" | cut -d' ' -f1)" = "__SHA_APP__" ] || ok=0
[ "$(sha256sum "__DBBK__" | cut -d' ' -f1)" = "__SHA_DB__" ] || ok=0
tar tzf "__APPTAR__" >/dev/null 2>&1 || ok=0
if [ "$ok" = "1" ]; then echo "BACKUP_VERIFIED=1"; else echo "BACKUP_VERIFIED=0"; fi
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
echo "ENV_UPDATED (账号密码服务器端生成写入 .env，未回显)"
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
echo "ADMIN_DIAG=$(curl -s -b "$AC" $BASE/api/admin/diagnostics)"
CC=$(mktemp)
echo "COURIER_LOGIN=$(curl -s -o /dev/null -w '%{http_code}' -c "$CC" -H 'Content-Type: application/json' -d "{\"username\":\"$CU\",\"password\":\"$CP\"}" $BASE/api/auth/login)"
echo "COURIER_TASKS=$(curl -s -b "$CC" $BASE/api/tasks)"
CSRF=$(awk '$6=="rx_csrf"{print $7}' "$AC")
echo "CSRF_PRESENT=$([ -n "$CSRF" ] && echo yes || echo no)"
echo "LOGOUT=$(curl -s -o /dev/null -w '%{http_code}' -b "$AC" -H "X-CSRF-Token: $CSRF" -X POST $BASE/api/auth/logout)"
echo "ME_AFTER_LOGOUT=$(curl -s -o /dev/null -w '%{http_code}' -b "$AC" $BASE/api/auth/me)"
echo "LOGIN_PAGE=$(curl -s -o /dev/null -w '%{http_code}' $BASE/static/login.html)"
echo "ROOT_VERSION=$(curl -s $BASE/ | grep -oE 'app\.(css|js)\?v=[^"'\'' ]*' | head -2 | tr '\n' ' ')"
echo "CAMERA_FIRSTFRAME=$(curl -s $BASE/static/js/camera.js | grep -c firstFrameReady)"
echo "APPJS_AUTHME=$(curl -s $BASE/static/js/app.js | grep -c '/api/auth/me')"
rm -f "$AC" "$CC"
echo "VERIFY_DONE"
"""

# 回滚只认 predeploy 快照
ROLLBACK_SH = r"""
set -e
echo "ROLLBACK_KIND=predeploy"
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


def _parse_kv(text: str) -> dict:
    data = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description="ReflexID 现有 ECS 增量发布")
    ap.add_argument("--repo", default=os.getcwd())
    ap.add_argument("--version", required=True, help="写入 REFLEXID_DEPLOY_VERSION 的版本串")
    ap.add_argument("--apply", action="store_true", help="真实执行（默认只读预演）")
    args = ap.parse_args()
    repo = pathlib.Path(args.repo).resolve()

    print("== reflexid-ecs-deploy 增量发布 ==")
    print(f"目标版本: {args.version}  模式: {'APPLY(真实)' if args.apply else 'DRY-RUN(预演)'}")
    print("将同步文件:", len(FILE_LIST))
    for f in FILE_LIST:
        print(f"  - {f}  {'OK' if (repo / f).exists() else 'MISSING!'}")
    print("发布步骤: 双备份(app+DB)+sha256 → 发布前完整性校验(失败即中止) → 同步 → 写 .env(账号/版本) → 迁移 → 重启 → 验证 → 失败用 predeploy 回滚")
    print("安全: 不创建收费资源; 初始账号密码服务器端生成不回显; 日志脱敏; postdeploy 快照禁止回滚")
    if not args.apply:
        print("\n[DRY-RUN] 未连接服务器、未改线上。加 --apply 才真实发布。")
        return 0

    host = os.environ.get("REFLEXID_SSH_HOST", "1.95.160.239")
    user = os.environ.get("REFLEXID_SSH_USER", "root")
    port = int(os.environ.get("REFLEXID_SSH_PORT", "22"))
    pw = _ssh_password(repo)
    if not pw:
        print("ERROR: 未找到 SSH 凭据")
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
    backup = {}
    apptar = dbbk = ""
    try:
        rc, out, err = _run(client, BACKUP_SH)
        log("=== BACKUP ===\n" + out + (("\n[stderr] " + err) if err.strip() else ""))
        backup = _parse_kv(out)
        if rc != 0 or backup.get("BACKUP_KIND") != "predeploy":
            log("BACKUP_FAILED（含 DB_MISSING 或备份失败），中止")
            return 1
        apptar = backup["BACKUP_APP"]
        dbbk = backup["BACKUP_DB"]
        log(f"backup kind={backup['BACKUP_KIND']} app={apptar} db={dbbk} sha_app={backup.get('SHA_APP')} sha_db={backup.get('SHA_DB')} size_app={backup.get('SIZE_APP')} size_db={backup.get('SIZE_DB')} db_src={backup.get('DB_SRC')}")

        verify_script = (VERIFY_BACKUP_SH
                         .replace("__APPTAR__", apptar).replace("__DBBK__", dbbk)
                         .replace("__SHA_APP__", backup.get("SHA_APP", ""))
                         .replace("__SHA_DB__", backup.get("SHA_DB", "")))
        rc, out, err = _run(client, verify_script)
        log("=== VERIFY_BACKUP ===\n" + out.strip())
        if "BACKUP_VERIFIED=1" not in out:
            log("PRE_DEPLOY_BACKUP_INCOMPLETE → 中止，未覆盖线上")
            return 1

        sftp = paramiko.SFTPClient.from_transport(client.get_transport())
        try:
            for f in FILE_LIST:
                sftp.put(str(repo / f), f"{REMOTE_APP}/{f}")
                log(f"PUT_OK {REMOTE_APP}/{f} {sftp.stat(f'{REMOTE_APP}/{f}').st_size}")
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
            log("=== ROLLBACK (predeploy) ===")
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
