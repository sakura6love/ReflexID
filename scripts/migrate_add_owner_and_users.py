"""历史库迁移：新增 users / sessions 表与 tasks.owner_id（可回滚）。

设计原则：
- 历史任务 owner_id 迁移后为**空串（无主）**，不分配给任何用户；仅管理员可见。
- 迁移前对 SQLite 数据库做文件级备份，回滚即从备份恢复（PG 请用 pg_dump/pg_restore）。

用法：
  python scripts/migrate_add_owner_and_users.py --apply
  python scripts/migrate_add_owner_and_users.py --revert --backup <备份文件>
（数据库地址取环境变量 REFLEXID_DATABASE_URL 或 --db 传入）
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.product import db  # noqa: E402


def _sqlite_path(db_url: str) -> str | None:
    if db_url.startswith("sqlite:///"):
        return db_url.replace("sqlite:///", "")
    return None


def _backup(db_url: str) -> str | None:
    path = _sqlite_path(db_url)
    if not path or not os.path.exists(path):
        return None
    backup_dir = os.path.join(os.path.dirname(os.path.abspath(path)) or ".", "backups")
    os.makedirs(backup_dir, exist_ok=True)
    backup = os.path.join(backup_dir, f"reflexid-{time.strftime('%Y%m%d-%H%M%S')}.db.bak")
    shutil.copy2(path, backup)
    return backup


def apply(db_url: str) -> None:
    backup = _backup(db_url)
    print(f"BACKUP={backup}" if backup else "BACKUP=SKIPPED (非 SQLite 或库不存在，请用 pg_dump 自行备份)")
    db.ensure_schema()
    print("APPLY_OK ensure_schema done; 历史任务 owner_id='' (无主，未分配给任何用户)")


def revert(backup_path: str) -> None:
    db_url = os.environ.get("REFLEXID_DATABASE_URL", "")
    path = _sqlite_path(db_url)
    if not path:
        print("REVERT_UNSUPPORTED：非 SQLite，请用 pg_restore 还原")
        return
    if not backup_path or not os.path.exists(backup_path):
        print("REVERT_FAIL：备份文件不存在")
        return
    shutil.copy2(backup_path, path)
    print(f"REVERT_OK restored {path} <- {backup_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="ReflexID 历史库迁移（owner_id/users/sessions）")
    parser.add_argument("--db", default=os.environ.get("REFLEXID_DATABASE_URL", ""))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--revert", action="store_true")
    parser.add_argument("--backup", default="")
    args = parser.parse_args()
    if args.db:
        os.environ["REFLEXID_DATABASE_URL"] = args.db
    db._engine = None
    if args.apply:
        apply(args.db)
    elif args.revert:
        revert(args.backup)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
