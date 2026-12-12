"""运行快照与清单版本恢复（任务 5）。

- 重建早期 28 条清单版本 manifest_v28.csv（早期逻辑：看不清包装硬纳入=设备SN），
  归档以对应旧运行（原公共 manifest_frozen.csv 后来被 21 条版本覆盖）。
- 为每个运行目录写 run_meta.json：git、模型、解析规则、方向策略、所用清单版本说明。
明确记录：旧运行引用的公共 manifest_frozen.csv 已被新 21 条覆盖，改以 manifest_v28.csv 归档对应；
新运行对应 manifest_frozen.csv(v21)。
"""
import csv
import glob
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

from backend.ocr_baseline import ANNOTATION_FIELDS

WORK = "dataset/annotation_work.csv"
OUTDIR = Path("dataset/eval_device1")
V28 = OUTDIR / "manifest_v28.csv"
V28_FIELDS = ANNOTATION_FIELDS + ["source_photo_type", "hard_sample", "truth_source"]


def rebuild_v28() -> int:
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))
    man = []
    for r in rows:
        if r["device_id"] != "device1" or r["region_status"] != "confirmed":
            continue
        if r["true_sn_status"] == "confirmed":
            ts, src, hard = r["true_sn"], "manual_confirmed", "False"
        elif r["true_sn_status"] == "unreadable":
            ts, src, hard = r["source_true_sn"], "device_sn(independent)", "True"
        else:
            continue
        m = {f: r.get(f, "") for f in ANNOTATION_FIELDS}
        m["true_sn"] = ts
        m["source_photo_type"] = r.get("source_photo_type", "")
        m["hard_sample"] = hard
        m["truth_source"] = src
        man.append(m)
    with open(V28, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=V28_FIELDS)
        w.writeheader()
        w.writerows(man)
    return len(man)


def _git() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"]).decode().strip()
    except Exception:
        return "unknown"


def main():
    n28 = rebuild_v28()
    g = _git()
    runs = {
        "dataset/eval_device1/run_20261213_031806":
            "v28(0°基线,含看不清硬纳入;原公共manifest后被覆盖为v21;对应恢复版manifest_v28.csv)",
        "dataset/eval_device1/dir_diag": "v28(方向诊断)",
        "dataset/eval_device1/dir_record": "v21(方向记录,仅确认子集)",
    }
    for d in glob.glob("dataset/eval_device1/dir_corrected/run_*"):
        runs[d] = "v21(方向校正,仅确认子集)"
    saved = 0
    for d, note in runs.items():
        p = Path(d)
        if not p.exists():
            continue
        meta = {
            "run_dir": d,
            "snapshot_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "git_commit": g,
            "manifest_note": note,
            "current_public_manifest": "dataset/eval_device1/manifest_frozen.csv (= v21)",
            "archived_manifest_v28": "dataset/eval_device1/manifest_v28.csv",
            "model": {"det": "PP-OCRv5_server_det", "rec": "PP-OCRv5_server_rec",
                      "device": "cpu", "enable_mkldnn": False},
            "parse_rule": "strip_label_prefix (SN:/S/N:/SERIAL NO: 明确分隔)",
            "direction_policy": "argmax(avg OCR score) over 0/90/180/270",
        }
        (p / "run_meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        saved += 1
    print(f"重建 manifest_v28: {n28} 行 -> {V28}")
    print(f"已写 run_meta 快照: {saved} 个运行目录")
    print("当前公共清单 manifest_frozen.csv = 21 条；旧 28 运行对应 manifest_v28.csv")


if __name__ == "__main__":
    main()