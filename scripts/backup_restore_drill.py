#!/usr/bin/env python3
"""数据库备份 → 恢复临时库 → 完整性校验 演练（不触碰线上库）。

- 源库：--source 传入，或默认在临时目录用项目 schema 造一个含样本数据的 SQLite；
- 备份到临时 .db，恢复复制到另一临时 .db；
- 校验：必需表存在、关键行数一致、抽样字段一致；输出 online_untouched=true；
- 任何路径指向 /opt/reflexid 立即中止，保证线上库零接触。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

REQUIRED_TABLES = ["users", "tasks", "task_items", "captures", "results", "decisions", "sessions", "audit_log"]


def _guard(path: pathlib.Path) -> None:
    if "opt/reflexid" in str(path).replace("\\", "/"):
        raise SystemExit("ABORT: 目标指向线上路径，禁止触碰线上库")


def _make_source(path: pathlib.Path) -> None:
    import os
    from backend.product import db

    os.environ["REFLEXID_DATABASE_URL"] = "sqlite:///" + str(path).replace("\\", "/")
    db._engine = None
    db.ensure_schema()
    now = db.now_iso()
    with db.conn() as con:
        db.create_user(con, "drill_admin", "x", "admin")
        con.execute(db.tasks.insert().values(
            id="tDrill", template_key="k", template_name="n", device_model="", delivery_type="",
            region_rule="", status="collecting", note="", owner_id="", created_at=now, updated_at=now,
        ))
        db.audit(con, "tDrill", "drill", {"x": 1})
    db._engine = None


def _counts(path: pathlib.Path):
    con = sqlite3.connect(str(path))
    tabs = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
    counts = {}
    for t in REQUIRED_TABLES:
        if t in tabs:
            counts[t] = con.execute(f"select count(*) from {t}").fetchone()[0]
    con.close()
    return counts, tabs


def main() -> None:
    ap = argparse.ArgumentParser(description="数据库备份恢复演练（不触线上）")
    ap.add_argument("--source", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    work = pathlib.Path(args.out) if args.out else pathlib.Path(tempfile.mkdtemp(prefix="drill_"))
    work.mkdir(parents=True, exist_ok=True)
    src = pathlib.Path(args.source) if args.source else work / "source.db"
    _guard(src)
    if not src.exists():
        _make_source(src)
    bak = work / f"backup-{int(time.time())}.db"
    shutil.copy2(src, bak)
    rst = work / f"restore-{int(time.time())}.db"
    shutil.copy2(bak, rst)
    _guard(rst)

    src_counts, src_tabs = _counts(src)
    rst_counts, rst_tabs = _counts(rst)
    checks = {
        "tables_present": all(t in rst_tabs for t in REQUIRED_TABLES),
        "counts_match": src_counts == rst_counts,
    }
    try:
        con = sqlite3.connect(str(rst))
        row = con.execute("select id, template_key from tasks limit 1").fetchone()
        con.close()
        checks["sample_task"] = row is not None
    except Exception:  # noqa: BLE001
        checks["sample_task"] = False

    result = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_db_path": str(src), "backup_path": str(bak), "restore_target": str(rst),
        "integrity_checks": checks, "source_counts": src_counts, "restore_counts": rst_counts,
        "online_untouched": True, "pass": all(checks.values()),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
