"""标注导出与检查：从工作草稿生成严格适配 backend.ocr_baseline 的标注文件。

安全/正确性要求:
    - 不修改源 annotations.csv 与原始照片。
    - annotations_v2.csv 仅含 ANNOTATION_FIELDS（严格适配评测）；额外状态/来源写入独立 meta CSV。
    - 导出前检查：必填、唯一编号、坐标边界、同任务两侧、真值确认、task_type/base_frame_id 一致性。
    - 待确认/看不清/半任务不静默丢弃，全部列入报告；部分导出显式命名为 pilot。
    - 同一双码任务仅确认一侧时，不作为完整双码任务导出（保留待办），列入报告。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from PIL import Image, ImageOps

from .annotation_draft import WORK_FIELDS
from .annotation_geometry import validate_box
from .ocr_baseline import ANNOTATION_FIELDS

META_FIELDS = [
    "sample_id", "region_status", "true_sn_status", "issue",
    "note", "object_role", "marking_type",
    "source_photo_type", "source_true_sn", "original_file",
]

DEFAULT_WORK = "dataset/annotation_work.csv"
DEFAULT_RAW = "dataset/raw"
DEFAULT_OUT = "dataset/annotations_v2.csv"
DEFAULT_META = "dataset/annotations_v2_meta.csv"
DEFAULT_REPORT = "dataset/annotations_v2_report.json"


def _read_csv(path: str | Path) -> list[dict]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _image_size(path: Path) -> tuple[int, int]:
    """EXIF 方向校正后的 (w, h)，与 quality.load_image 一致。"""
    with Image.open(path) as im:
        transposed = ImageOps.exif_transpose(im)
        return transposed.size


def _pilot_name(path: Path) -> Path:
    if "_pilot" in path.stem:
        return path
    return path.with_name(f"{path.stem}_pilot{path.suffix}")


def _region_ready(row: dict) -> bool:
    """区域是否可导出：已框选 + 真值已确认 + 真值非空。"""
    return (
        row.get("region_status") == "confirmed"
        and row.get("true_sn_status") == "confirmed"
        and bool((row.get("true_sn") or "").strip())
    )


def export(
    work_csv: str | Path = DEFAULT_WORK,
    raw_dir: str | Path = DEFAULT_RAW,
    out_csv: str | Path = DEFAULT_OUT,
    meta_csv: str | Path = DEFAULT_META,
    report_path: str | Path = DEFAULT_REPORT,
) -> dict:
    """执行导出与检查。返回摘要字典。"""
    rows = _read_csv(work_csv)
    raw_path = Path(raw_dir)
    expected = len(rows)

    reasons: list[dict] = []
    structural_errors: list[str] = []

    # 1) 唯一 sample_id
    seen: set[str] = set()
    for r in rows:
        sid = r.get("sample_id", "")
        if not sid:
            structural_errors.append("存在空 sample_id")
            continue
        if sid in seen:
            structural_errors.append(f"重复 sample_id: {sid}")
        seen.add(sid)

    # 2) dual 任务一致性（task_type / base_frame_id / frame_id 一致）
    dual_groups: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("task_type") == "dual":
            dual_groups.setdefault(r.get("pair_id", ""), []).append(r)
    for pid, grp in dual_groups.items():
        if not pid:
            structural_errors.append("dual 任务 pair_id 为空")
            continue
        ttypes = {g.get("task_type") for g in grp}
        if ttypes != {"dual"}:
            structural_errors.append(f"任务 {pid} task_type 不一致: {sorted(ttypes)}")
        rts = {g.get("region_type") for g in grp}
        if rts != {"printed", "engraved"}:
            structural_errors.append(f"任务 {pid} 侧不完整: {sorted(rts)}")
        bases = {g.get("base_frame_id") for g in grp}
        frames = {g.get("frame_id") for g in grp}
        if len(bases) > 1:
            structural_errors.append(f"任务 {pid} base_frame_id 不一致: {sorted(bases)}")
        if len(frames) > 1:
            structural_errors.append(f"任务 {pid} frame_id 不一致（应同帧）: {sorted(frames)}")
        if bases != frames:
            structural_errors.append(f"任务 {pid} base_frame_id 与 frame_id 不一致")

    if structural_errors:
        report = {
            "status": "error", "expected_regions": expected,
            "structural_errors": structural_errors, "exported": False,
        }
        Path(report_path).parent.mkdir(parents=True, exist_ok=True)
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return report

    # 3) 分类：确认可导出 / 待确认 / 看不清 / 坐标非法 / 半任务
    export_rows: list[dict] = []
    meta_rows: list[dict] = []
    pending: list[str] = []
    unreadable: list[str] = []
    invalid_coord: list[str] = []
    incomplete_dual: list[str] = []

    # dual 任务完整性：两侧都必须 ready
    dual_ready_by_pair: dict[str, list[dict]] = {}
    for pid, grp in dual_groups.items():
        dual_ready_by_pair[pid] = grp

    size_cache: dict[str, tuple[int, int]] = {}

    def _size(filename: str) -> tuple[int, int]:
        if filename not in size_cache:
            size_cache[filename] = _image_size(raw_path / filename)
        return size_cache[filename]

    handled_dual_pairs: set[str] = set()
    for r in rows:
        sid = r["sample_id"]
        ttype = r.get("task_type")

        if ttype == "dual":
            pid = r.get("pair_id", "")
            if pid in handled_dual_pairs:
                continue
            handled_dual_pairs.add(pid)
            grp = dual_ready_by_pair.get(pid, [])
            grp_ready = all(_region_ready(g) for g in grp) and len(grp) == 2
            if grp_ready:
                # 两侧都确认且真值齐备，才检查坐标合法性
                coord_ok = True
                for g in grp:
                    try:
                        iw, ih = _size(g["filename"])
                        x, y = int(g["x"]), int(g["y"])
                        w, h = int(g["width"]), int(g["height"])
                    except (ValueError, FileNotFoundError):
                        coord_ok = False
                        invalid_coord.append(g["sample_id"])
                        continue
                    errs = validate_box(x, y, w, h, iw, ih)
                    if errs:
                        coord_ok = False
                        invalid_coord.append(g["sample_id"])
                if coord_ok:
                    for g in grp:
                        export_rows.append(_to_v2(g))
                        meta_rows.append(_to_meta(g))
            else:
                # 未全部确认：保留待办，不计入坐标非法
                incomplete_dual.append(pid)
                for g in grp:
                    if not _region_ready(g):
                        if g.get("true_sn_status") == "unreadable":
                            unreadable.append(g["sample_id"])
                        else:
                            pending.append(g["sample_id"])
            continue

        # single 区域
        if _region_ready(r):
            try:
                iw, ih = _size(r["filename"])
                errs = validate_box(int(r["x"]), int(r["y"]),
                                    int(r["width"]), int(r["height"]), iw, ih)
            except (ValueError, FileNotFoundError):
                errs = ["读取尺寸或坐标失败"]
            if errs:
                invalid_coord.append(sid)
            else:
                export_rows.append(_to_v2(r))
                meta_rows.append(_to_meta(r))
        else:
            if r.get("true_sn_status") == "unreadable":
                unreadable.append(sid)
            else:
                pending.append(sid)

    # 4) 完整性判定 & 文件命名（部分导出 -> pilot）
    exported = len(export_rows)
    is_complete = (
        exported == expected
        and not pending and not unreadable and not invalid_coord and not incomplete_dual
    )
    out_path = Path(out_csv)
    meta_path = Path(meta_csv)
    if not is_complete:
        out_path = _pilot_name(out_path)
        meta_path = _pilot_name(meta_path)

    # 5) 写出
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ANNOTATION_FIELDS)
        writer.writeheader()
        writer.writerows(export_rows)

    meta_path.parent.mkdir(parents=True, exist_ok=True)
    with open(meta_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=META_FIELDS)
        writer.writeheader()
        writer.writerows(meta_rows)

    # 6) 报告
    report = {
        "status": "ok",
        "is_pilot": not is_complete,
        "expected_regions": expected,
        "exported_regions": exported,
        "pending_regions": len(pending),
        "unreadable_regions": len(unreadable),
        "invalid_coord_regions": len(invalid_coord),
        "incomplete_dual_tasks": len(incomplete_dual),
        "reasons": {
            "pending_sample_ids": pending,
            "unreadable_sample_ids": unreadable,
            "invalid_coord_sample_ids": invalid_coord,
            "incomplete_dual_pair_ids": incomplete_dual,
        },
        "files": {
            "annotations": str(out_path),
            "meta": str(meta_path),
        },
        "note": (
            "部分导出(pilot)：未覆盖全部预期区域或存在待确认/看不清/半任务，"
            "不得当作完整数据集结果。" if not is_complete else "完整导出。"
        ),
    }
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["report_path"] = str(report_path)
    return report


def _to_v2(row: dict) -> dict:
    """提取严格 ANNOTATION_FIELDS 字段。"""
    out = {}
    for field in ANNOTATION_FIELDS:
        if field in ("x", "y", "width", "height"):
            out[field] = str(int(row.get(field) or 0))
        else:
            out[field] = row.get(field, "")
    return out


def _to_meta(row: dict) -> dict:
    return {field: row.get(field, "") for field in META_FIELDS}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出适配 ocr_baseline 的标注 v2 与检查报告")
    parser.add_argument("--work", default=DEFAULT_WORK)
    parser.add_argument("--raw-dir", default=DEFAULT_RAW)
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--meta", default=DEFAULT_META)
    parser.add_argument("--report", default=DEFAULT_REPORT)
    args = parser.parse_args(argv)

    report = export(args.work, args.raw_dir, args.out, args.meta, args.report)

    if report["status"] == "error":
        print("导出失败（结构错误）:")
        for e in report["structural_errors"]:
            print(f"  - {e}")
        print(f"报告: {args.report}")
        return 1

    print(f"导出状态: {'pilot(部分)' if report['is_pilot'] else '完整'}")
    print(f"预期区域: {report['expected_regions']}")
    print(f"已导出: {report['exported_regions']}")
    print(f"待确认: {report['pending_regions']}")
    print(f"看不清: {report['unreadable_regions']}")
    print(f"坐标非法: {report['invalid_coord_regions']}")
    print(f"半任务(双码缺一侧): {report['incomplete_dual_tasks']}")
    print(f"标注文件: {report['files']['annotations']}")
    print(f"meta 文件: {report['files']['meta']}")
    print(f"报告: {report['report_path']}")
    if report["is_pilot"]:
        print("注意: " + report["note"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
