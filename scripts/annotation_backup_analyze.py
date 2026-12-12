"""备份旧标注状态 + 身份/数据/设备核查（只读分析，不修改任何源文件）。"""
import csv
import hashlib
import json
import shutil
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

OLD_COMMIT = "7cf2369"  # 本地拉取新数据前的 commit（含旧 45 张 device1 图片）
DATASET = Path("dataset")


def md5_file(p: Path) -> str | None:
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


def git_md5(fn: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "show", f"{OLD_COMMIT}:dataset/raw/{fn}"],
            stderr=subprocess.DEVNULL,
        )
        return hashlib.md5(out).hexdigest()
    except Exception:
        return None


def main():
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = DATASET / f"_backup_{ts}"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # 备份工作草稿 + 关联标注状态文件
    targets = [
        "annotation_work.csv",
        "annotations_v2_pilot.csv",
        "annotations_v2_meta_pilot.csv",
        "annotations_v2_report.json",
    ]
    manifest = {"timestamp": ts, "files": {}}
    for name in targets:
        src = DATASET / name
        if src.exists():
            dst = backup_dir / name
            shutil.copy2(src, dst)
            manifest["files"][name] = {
                "md5": md5_file(src),
                "bytes": src.stat().st_size,
            }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[备份] 目录: {backup_dir}")
    for n, info in manifest["files"].items():
        print(f"  {n}: md5={info['md5']} bytes={info['bytes']}")

    # 读取旧草稿与新标注
    work = list(csv.DictReader(open(DATASET / "annotation_work.csv", encoding="utf-8")))
    ann = list(csv.DictReader(open(DATASET / "annotations.csv", encoding="utf-8")))
    work_fns = {r["filename"] for r in work}
    ann_fns = {r["filename"] for r in ann}
    print(f"\n[核查] 旧草稿行数={len(work)} 涉及图片={len(work_fns)}")
    print(f"[核查] 新 annotations 行数={len(ann)} 图片={len(ann_fns)}")
    print(f"[核查] 旧草稿图片在新标注中命中: {len(work_fns & ann_fns)}/{len(work_fns)}")
    miss = sorted(work_fns - ann_fns)
    if miss:
        print(f"[核查] 旧草稿中、新标注缺失的图片: {miss}")

    # sample_id 是否行号生成？（旧 sample_id 应基于 filename stem）
    import re

    looks_like_rowidx = all(re.fullmatch(r"\d+", r["sample_id"] or "") for r in work)
    print(f"[核查] 旧 sample_id 是否纯行号: {looks_like_rowidx}")
    print(f"[核查] 旧 sample_id 示例: {[r['sample_id'] for r in work[:3]]}")

    # 旧图 vs 新图内容哈希对比（检测图片是否被替换）
    same = changed = old_missing = 0
    changed_list = []
    for fn in sorted(work_fns & ann_fns):
        g = git_md5(fn)
        c = md5_file(DATASET / "raw" / fn)
        if g is None:
            old_missing += 1
            continue
        if g == c:
            same += 1
        else:
            changed += 1
            changed_list.append(fn)
    print(f"\n[图片内容] 同名旧图 与 新图 相同={same} 变化={changed} 旧图不可得={old_missing}")
    for fn in changed_list[:20]:
        print(f"  变化: {fn}")

    # 设备核查：数量、真实SN、跨设备重复图片
    dev_count = Counter(r["device_id"] for r in ann)
    dev_true = defaultdict(set)
    for r in ann:
        dev_true[r["device_id"]].add((r.get("true_sn") or "").strip())
    print(f"\n[设备] 数量: {dict(dev_count)}")
    print(f"[设备] 每设备 true_sn: { {d: sorted(s) for d, s in dev_true.items()} }")
    hash_dev = defaultdict(set)
    for r in ann:
        h = md5_file(DATASET / "raw" / r["filename"])
        if h:
            hash_dev[h].add(r["device_id"])
    cross = {h: sorted(d) for h, d in hash_dev.items() if len(d) > 1}
    print(f"[设备] 跨设备相同内容图片组数: {len(cross)}")
    print(f"[设备] 每设备图片大小样例:")
    for d in sorted(dev_count):
        sizes = [(DATASET / "raw" / r["filename"]).stat().st_size
                 for r in ann if r["device_id"] == d and (DATASET / "raw" / r["filename"]).exists()]
        if sizes:
            print(f"   {d}: n={len(sizes)} size[min/avg/max]={min(sizes)}/{sum(sizes)//len(sizes)}/{max(sizes)}")


if __name__ == "__main__":
    main()
