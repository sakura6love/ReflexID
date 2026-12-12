"""生成固定设备划分清单（device_split.json）。

device1=开发集(dev)、device2=开发验证(dev_val)、device3=最终留出测试(test_holdout)。
核实：三台设备 true_sn 各异、跨设备无相同内容图片（见 annotation_backup_analyze 输出）。
"""
import csv
import json
from collections import defaultdict

SPLIT_MAP = {"device1": "dev", "device2": "dev_val", "device3": "test_holdout"}


def main():
    rows = list(csv.DictReader(open("dataset/annotations.csv", encoding="utf-8")))
    dev_true = defaultdict(set)
    dev_count = defaultdict(int)
    for r in rows:
        dev_true[r["device_id"]].add((r.get("true_sn") or "").strip())
        dev_count[r["device_id"]] += 1

    split = {
        "note": ("三台 distinct physical devices（各 true_sn 不同、跨设备无重复图片）；"
                 "当前无训练任务，不强行划训练集；拍摄会话未知保持 unknown，不凭文件编号拼连拍。"),
        "devices": {},
    }
    for d in sorted(dev_count):
        split["devices"][d] = {
            "split": SPLIT_MAP.get(d, "unknown"),
            "true_sn": sorted(x for x in dev_true[d] if x),
            "photos": dev_count[d],
        }
    with open("dataset/device_split.json", "w", encoding="utf-8") as f:
        json.dump(split, f, ensure_ascii=False, indent=2)
    print(json.dumps(split, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
