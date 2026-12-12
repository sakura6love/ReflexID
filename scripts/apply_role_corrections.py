"""应用用户已核实的四条对象身份/标记形式（仅改元数据，不动坐标/真值/region_type 来源）。

- dual_01_eng / dual_12_eng: object_role=package, marking_type=printed_label
- dual_01_prt / dual_12_prt: object_role=body,  marking_type=unknown, 备注“机身底壳低对比表面标记，具体工艺待确认”
保留 sample_id、框坐标、真值、旧 region_type；记录修改依据到 role_corrections.json。
其他记录不据此批量交换。
"""
import csv
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

from backend.annotation_draft import WORK_FIELDS

WORK = Path("dataset/annotation_work.csv")
CORR = {
    "device1_dual_01_eng": {"object_role": "package", "marking_type": "printed_label",
                            "note_append": "人工核实：纸箱印刷标签"},
    "device1_dual_12_eng": {"object_role": "package", "marking_type": "printed_label",
                            "note_append": "人工核实：纸箱印刷标签"},
    "device1_dual_01_prt": {"object_role": "body", "marking_type": "unknown",
                            "note_append": "机身底壳低对比表面标记，具体工艺待确认"},
    "device1_dual_12_prt": {"object_role": "body", "marking_type": "unknown",
                            "note_append": "机身底壳低对比表面标记，具体工艺待确认"},
}
BASIS = "用户完整原图+坐标核实 (2026-12-13)"


def main():
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = Path("dataset") / f"_backup_rolectx_{ts}"
    bak.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORK, bak / "annotation_work.csv")

    basis = []
    for r in rows:
        sid = r["sample_id"]
        if sid not in CORR:
            continue
        c = CORR[sid]
        before = {"object_role": r.get("object_role", ""),
                  "marking_type": r.get("marking_type", ""),
                  "note": r.get("note", ""),
                  "region_type_source": r.get("region_type", "")}
        r["object_role"] = c["object_role"]
        r["marking_type"] = c["marking_type"]
        if c["note_append"] and c["note_append"] not in (r.get("note") or ""):
            cur = (r.get("note") or "").strip()
            r["note"] = (cur + " | " + c["note_append"]).strip(" |") if cur else c["note_append"]
        basis.append({
            "sample_id": sid,
            "before": before,
            "after": {"object_role": r["object_role"], "marking_type": r["marking_type"],
                      "note": r["note"], "region_type_source": r.get("region_type", "")},
            "basis": BASIS,
        })

    with open(WORK, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=WORK_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in WORK_FIELDS})

    out = Path("dataset/eval_device1/role_corrections.json")
    out.write_text(json.dumps({"applied": basis, "backup": str(bak)},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已应用 {len(basis)} 条；备份 {bak}；依据记录 {out}")
    for b in basis:
        print(f"  {b['sample_id']}: object_role={b['after']['object_role']} "
              f"marking_type={b['after']['marking_type']} (region_type来源={b['after']['region_type_source']})")


if __name__ == "__main__":
    main()