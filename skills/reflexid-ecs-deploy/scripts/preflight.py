#!/usr/bin/env python3
"""ReflexID 现有 ECS 增量发布 —— 只读预演（默认 dry-run）。

安全边界：
- 不连接服务器、不创建/销毁任何云资源（无 ECS/EIP/安全组）；
- 不读取、不打印任何密码 / AK/SK / 完整连接串；
- 仅读取本地 Git 仓库状态并生成计划。
真实执行需显式 `--apply` 且由操作者另行注入 SSH 凭据（本脚本不含任何执行逻辑）。
"""

from __future__ import annotations

import argparse
import os
import subprocess


def _git(args: list[str], cwd: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=30,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> None:
    parser = argparse.ArgumentParser(description="ReflexID ECS 增量发布只读预演")
    parser.add_argument("--repo", default=os.getcwd())
    parser.add_argument("--apply", action="store_true",
                        help="预留：真实执行需单独授权与凭据；默认仅预演")
    args = parser.parse_args()
    repo = args.repo

    head = _git(["rev-parse", "--short", "HEAD"], repo)
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo)
    status = _git(["status", "--short"], repo)
    diffstat = _git(["diff", "--stat"], repo)

    print("== ReflexID ECS 增量发布预演（READ-ONLY，不创建任何资源）==")
    print(f"分支: {branch or '(未知)'}   目标版本(HEAD): {head or '(未知)'}")
    print("变更清单(git status):")
    print(status or "(无未提交变更)")
    print("差异统计(git diff --stat):")
    print(diffstat or "(无)")
    print("-" * 60)
    print("备份计划   : 发布前对 /opt/reflexid/app 打 tar 快照 + sha256 校验（复用现有 backups 目录）")
    print("发布计划   : 备份 → 增量同步变更文件 → 写 REFLEXID_DEPLOY_VERSION=<HEAD> → 重启单 worker(uvicorn)")
    print("健康检查点 : GET /api/health(version==HEAD) / GET /api/ready(model_loaded==true) / nginx -t")
    print("回滚计划   : 解压最近 tar 快照覆盖 app 目录 → 重启 → 复验 /api/health；数据目录与证书不动")
    print("安全声明   : 本脚本不联网、不改线上、不读取或打印任何凭据")
    if args.apply:
        print("\n[提示] --apply 属真实发布，需单独授权与真实 SSH 凭据；本 Skill 默认仅预演，不执行。")


if __name__ == "__main__":
    main()
