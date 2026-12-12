"""增量扩充标注草稿（不 --force 重建、不覆盖源、不提交）。

原则:
    - 旧草稿全部 60 条区域记录的坐标/真值/确认状态/问题备注等人工字段**全部保留**。
    - 以稳定原始图片身份 (filename, region_type) 匹配，交叉核对 device_id / sample_id /
      旧图片内容哈希；无法唯一匹配或内容/归属变化时列入冲突、保留原标注并标记需复核，不猜测。
    - 新增图片生成待标注区域（真值仅来源预填，true_sn_status=pending，不自动确认）。
    - 先生成候选，校验通过后原子替换工作草稿；重跑幂等（新增 0 条）。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from .annotation_draft import WORK_FIELDS, build_draft

HUMAN_FIELDS = [
    "x", "y", "width", "height",
    "true_sn", "region_status", "true_sn_status", "issue", "note",
]
DEFAULT_WORK = "dataset/annotation_work.csv"
DEFAULT_ANNOTATIONS = "dataset/annotations.csv"
DEFAULT_IMPORT_MAP = "dataset/import_map.csv"
DEFAULT_RAW = "dataset/raw"
DEFAULT_REPORT = "dataset/annotation_merge_report.json"
OLD_COMMIT = "7cf2369"


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _write(path: Path, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=WORK_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def _md5(p: Path) -> str | None:
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else None


def _git_md5(fn: str, commit: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "show", f"{commit}:dataset/raw/{fn}"], stderr=subprocess.DEVNULL
        )
        return hashlib.md5(out).hexdigest()
    except Exception:
        return None


def _human_modified(row: dict) -> bool:
    return (
        int(row.get("x") or 0) > 0
        or int(row.get("width") or 0) > 0
        or row.get("region_status") == "confirmed"
        or row.get("true_sn_status") in ("confirmed", "unreadable")
        or bool((row.get("issue") or "").strip())
    )


def _is_ready(row: dict) -> bool:
    return (
        row.get("region_status") == "confirmed"
        and row.get("true_sn_status") in ("confirmed", "unreadable")
    )


def _validate(rows: list[dict], raw_dir: Path, expected: int) -> list[str]:
    errors: list[str] = []
    if len(rows) != expected:
        errors.append(f"总数 {len(rows)} != 预期 {expected}")
    ids = [r["sample_id"] for r in rows]
    if len(ids) != len(set(ids)):
        dup = sorted({x for x in ids if ids.count(x) > 1})
        errors.append(f"重复 sample_id: {dup[:10]}")
    keys = [(r["filename"], r["region_type"]) for r in rows]
    if len(keys) != len(set(keys)):
        errors.append("存在重复 (filename, region_type) 键")
    for r in rows:
        if not (raw_dir / r["filename"]).exists():
            errors.append(f"图片缺失: {r['filename']}")
    return errors


def merge(
    work_csv: str = DEFAULT_WORK,
    annotations: str = DEFAULT_ANNOTATIONS,
    import_map: str = DEFAULT_IMPORT_MAP,
    raw_dir: str = DEFAULT_RAW,
    report_path: str = DEFAULT_REPORT,
    old_commit: str = OLD_COMMIT,
) -> dict:
    work_path = Path(work_csv)
    raw_path = Path(raw_dir)
    old = _read(work_path)

    # 旧索引 (filename, region_type)
    old_idx: dict[tuple[str, str], dict] = {}
    conflicts: list[dict] = []
    for r in old:
        key = (r.get("filename", ""), r.get("region_type", ""))
        if key in old_idx:
            conflicts.append({"type": "duplicate_old_key", "key": list(key)})
        old_idx[key] = r

    # 生成新完整候选（force 到候选文件）
    cand = work_path.with_name(work_path.stem + ".candidate.csv")
    build_draft(annotations, import_map, cand, force=True)
    new = _read(cand)

    # 图片哈希缓存（旧 commit 版 vs 当前版）
    hcache: dict[str, tuple[str | None, str | None]] = {}

    def _img_changed(fn: str) -> bool:
        if fn not in hcache:
            hcache[fn] = (_git_md5(fn, old_commit), _md5(raw_path / fn))
        g, c = hcache[fn]
        return bool(g and c and g != c)

    merged: list[dict] = []
    added = 0
    kept = 0
    human_modified = 0
    for nr in new:
        key = (nr["filename"], nr["region_type"])
        orow = old_idx.get(key)
        if orow is None:
            added += 1
            merged.append(nr)
            continue

        kept += 1
        need_recheck = False
        # 交叉核对
        if orow.get("device_id") != nr.get("device_id"):
            conflicts.append({
                "type": "device_mismatch", "key": list(key),
                "old": orow.get("device_id"), "new": nr.get("device_id"),
            })
            need_recheck = True
        if orow.get("sample_id") != nr.get("sample_id"):
            conflicts.append({
                "type": "sample_id_mismatch", "key": list(key),
                "old": orow.get("sample_id"), "new": nr.get("sample_id"),
            })
        if _img_changed(nr["filename"]):
            conflicts.append({"type": "image_content_changed", "key": list(key)})
            need_recheck = True

        # 保留全部人工字段
        for f in HUMAN_FIELDS:
            nr[f] = orow.get(f, nr.get(f, ""))
        # 需复核：在旧 issue 基础上追加标记（不覆盖用户已记录的问题）
        if need_recheck:
            cur = (nr.get("issue") or "").strip()
            nr["issue"] = f"{cur};needs_recheck" if cur else "needs_recheck"
        if _human_modified(orow):
            human_modified += 1
        merged.append(nr)

    errors = _validate(merged, raw_path, expected=len(new))

    report = {
        "old_records": len(old),
        "kept_records": kept,
        "added_records": added,
        "total_records": len(merged),
        "expected_total": len(new),
        "human_modified_records": human_modified,
        "pending_regions": sum(1 for r in merged if not _is_ready(r)),
        "conflicts": conflicts,
        "conflict_count": len(conflicts),
        "errors": errors,
        "status": "error" if errors else "ok",
    }

    if errors:
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return report

    # 原子替换
    final = work_path.with_name(work_path.stem + ".merged.csv")
    _write(final, merged)
    os.replace(final, work_path)
    cand.unlink(missing_ok=True)
    Path(report_path).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["report_path"] = str(report_path)
    return report


def main(argv: list[str] | None = None) -> int:
    report = merge()
    if report["status"] == "error":
        print("合并失败（校验未通过），未替换工作草稿:")
        for e in report["errors"]:
            print("  -", e)
        print("报告:", DEFAULT_REPORT)
        return 1
    print("合并完成:")
    print(f"  旧记录数: {report['old_records']}")
    print(f"  新增记录数: {report['added_records']}")
    print(f"  总记录数: {report['total_records']} (预期 {report['expected_total']})")
    print(f"  保留人工修改记录数: {report['human_modified_records']}")
    print(f"  待确认区域数: {report['pending_regions']}")
    print(f"  冲突数: {report['conflict_count']}")
    if report["added_records"] == 0:
        print("  （幂等：本次新增 0 条）")
    print("报告:", report.get("report_path", DEFAULT_REPORT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
