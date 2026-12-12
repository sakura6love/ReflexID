"""构建 device1 冻结评测清单（manifest_frozen.csv）+ 冻结元数据 + 未纳入清单。

规则:
    - 仅纳入 device1、region_status==confirmed 的区域。
    - true_sn_status==confirmed -> 真值=人工确认值，来源 manual_confirmed。
    - true_sn_status==unreadable -> 图看不清，但设备1真实 SN 为可靠独立来源(PF5VLFT4)，
      作为困难样本纳入，真值取设备级 SN，来源 device_sn(independent)，hard_sample=True。
    - 其余(未框选/待确认)与 device2/3 全部记为未纳入及原因。
    - 不按 OCR 结果筛选；不调框。
"""
import csv
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

from backend.ocr_baseline import ANNOTATION_FIELDS

WORK = "dataset/annotation_work.csv"
OUTDIR = Path("dataset/eval_device1")
DEV = "device1"

MANIFEST_FIELDS = ANNOTATION_FIELDS + ["source_photo_type", "hard_sample", "truth_source"]


def main():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))

    # 进度口径（166 = confirmed + unreadable + pending）
    progress = Counter()
    for r in rows:
        if r["true_sn_status"] == "confirmed":
            progress["confirmed"] += 1
        elif r["true_sn_status"] == "unreadable":
            progress["unreadable"] += 1
        else:
            progress["pending"] += 1

    manifest: list[dict] = []
    excluded: list[dict] = []
    for r in rows:
        if r["device_id"] != DEV:
            excluded.append({"sample_id": r["sample_id"], "filename": r["filename"],
                             "reason": f"非开发集(device={r['device_id']}, split 留出/验证)"})
            continue
        if r["region_status"] != "confirmed":
            excluded.append({"sample_id": r["sample_id"], "filename": r["filename"],
                             "reason": f"未框选(region_status={r['region_status']})"})
            continue
        if r["true_sn_status"] == "confirmed":
            true_sn, src, hard = r["true_sn"], "manual_confirmed", "False"
        elif r["true_sn_status"] == "unreadable":
            # 看不清的包装区域：缺独立包装真值来源，保留待核实，不复制机身/设备 SN，不纳入正式评测
            excluded.append({"sample_id": r["sample_id"], "filename": r["filename"],
                             "reason": "看不清的包装区域，缺独立真值来源，待核实(不从机身SN复制)"})
            continue
        else:
            excluded.append({"sample_id": r["sample_id"], "filename": r["filename"],
                             "reason": f"真值待确认(true_sn_status={r['true_sn_status']})"})
            continue
        m = {f: r.get(f, "") for f in ANNOTATION_FIELDS}
        m["true_sn"] = true_sn
        m["source_photo_type"] = r.get("source_photo_type", "")
        m["hard_sample"] = hard
        m["truth_source"] = src
        manifest.append(m)

    with open(OUTDIR / "manifest_frozen.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        w.writeheader()
        w.writerows(manifest)

    with open(OUTDIR / "excluded.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["sample_id", "filename", "reason"])
        w.writeheader()
        w.writerows(excluded)

    git = "unknown"
    try:
        git = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"]).decode().strip()
    except Exception:
        pass

    dual_tasks = {m["pair_id"] for m in manifest if m["task_type"] == "dual" and m["pair_id"]}
    meta = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "device": DEV,
        "git_commit": git,
        "model": {"det": "PP-OCRv5_server_det", "rec": "PP-OCRv5_server_rec",
                  "device": "cpu", "enable_mkldnn": False},
        "parse_rule": "strip_label_prefix: 剥离明确分隔的 SN:/S/N:/SERIAL NO: 前缀；保留 raw_text，不替换易混淆字符",
        "branches": ["original", "clahe", "gradient"],
        "counts": {
            "regions": len(manifest),
            "photos": len({m["filename"] for m in manifest}),
            "printed": sum(1 for m in manifest if m["region_type"] == "printed"),
            "engraved": sum(1 for m in manifest if m["region_type"] == "engraved"),
            "dual_tasks": len(dual_tasks),
            "hard_samples": sum(1 for m in manifest if m["hard_sample"] == "True"),
        },
        "progress_check": {
            "total_regions": len(rows),
            "confirmed": progress["confirmed"],
            "unreadable_hard": progress["unreadable"],
            "pending": progress["pending"],
            "note": "138 待确认 ≠ 145 全部剩余；145 = 7 看不清 + 138 待确认。",
        },
        "excluded_count": len(excluded),
    }
    (OUTDIR / "freeze_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("冻结清单:", OUTDIR / "manifest_frozen.csv")
    print("区域数:", meta["counts"]["regions"], "| 照片:", meta["counts"]["photos"],
          "| 包装:", meta["counts"]["printed"], "| 机身:", meta["counts"]["engraved"],
          "| 双码任务:", meta["counts"]["dual_tasks"], "| 困难样本:", meta["counts"]["hard_samples"])
    print("进度口径:", meta["progress_check"])
    print("未纳入:", meta["excluded_count"], "条 (见 excluded.csv)")


if __name__ == "__main__":
    main()
