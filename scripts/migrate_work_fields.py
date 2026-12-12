"""为现有标注草稿补充独立字段 object_role / marking_type（默认 unknown）。

- 保留 sample_id、旧 region_type（来源记录）等所有既有字段与值。
- 新字段默认 unknown，等待人工确认；不依据裁剪图/OCR/VLM 自动判定身份或标记形式。
- 覆盖前先备份到 dataset/_backup_workfields_<ts>/。
"""
import csv
import os
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

from backend.annotation_draft import WORK_FIELDS

WORK = Path("dataset/annotation_work.csv")


def main():
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = Path("dataset") / f"_backup_workfields_{ts}"
    bak.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORK, bak / "annotation_work.csv")

    changed = 0
    for r in rows:
        if not (r.get("object_role") or "").strip():
            r["object_role"] = "unknown"
            changed += 1
        if not (r.get("marking_type") or "").strip():
            r["marking_type"] = "unknown"
            changed += 1

    with open(WORK, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=WORK_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in WORK_FIELDS})

    print(f"迁移 {len(rows)} 行，字段补齐 {changed} 项；备份 {bak}")
    print("object_role:", dict(Counter(r["object_role"] for r in rows)))
    print("marking_type:", dict(Counter(r["marking_type"] for r in rows)))


if __name__ == "__main__":
    main()
