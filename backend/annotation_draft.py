"""真实数据转换：生成区域标注草稿（不改源文件）。

读取 dataset/annotations.csv 与 dataset/import_map.csv，生成独立的可编辑工作文件
`dataset/annotation_work.csv`（60 条区域记录），保留原始来源、拍摄条件与原文件名映射。

规则:
    - engraved_only: 每张 1 条 engraved 区域记录（task_type=single）
    - printed_only : 每张 1 条 printed  区域记录（task_type=single）
    - dual_code    : 每张 2 条记录（printed + engraved，task_type=dual），
                     两侧共享 filename/frame_id/pair_id/base_frame_id，
                     sample_id 分别唯一；不同原始照片使用不同 frame_id。
    - 第一轮仅 single_frame：每张双码照片为独立任务，base_frame_id=该帧。
    - split 统一 val（开发集）；session 未知标记为 unknown。
    - true_sn 仅用源值预填为「待确认」，true_sn_status=pending；不视为真值。

不覆盖原始照片与 annotations.csv。重复运行会重写工作草稿（但若已存在则默认不覆盖，
除非 --force），以保护人工标注进度。
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .ocr_baseline import ANNOTATION_FIELDS

WORK_FIELDS = ANNOTATION_FIELDS + [
    "region_status",      # pending / confirmed
    "true_sn_status",     # pending / confirmed / unreadable
    "issue",              # "" / unreadable / out_of_image / wrong_category / other
    "note",
    "object_role",        # body / package / unknown（人工确认；不由裁剪/OCR/VLM 自动判定）
    "marking_type",       # engraved / printed_label / unknown（人工确认）
    "source_photo_type",  # engraved_only / printed_only / dual_code
    "source_true_sn",     # 源标注里的 true_sn（仅参考）
    "original_file",      # import_map 中的原始文件名
]

DEFAULT_ANNOTATIONS = "dataset/annotations.csv"
DEFAULT_IMPORT_MAP = "dataset/import_map.csv"
DEFAULT_WORK = "dataset/annotation_work.csv"


def _read_csv(path: str | Path) -> list[dict]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _read_import_map(path: str | Path) -> dict[str, str]:
    """返回 imported_as -> original 的映射。"""
    mapping: dict[str, str] = {}
    for row in _read_csv(path):
        imported = (row.get("imported_as") or "").strip()
        original = (row.get("original") or "").strip()
        if imported:
            mapping[imported] = original
    return mapping


def _make_row(
    *,
    sample_id: str,
    row: dict,
    filename: str,
    frame_id: str,
    pair_id: str,
    base_frame_id: str,
    region_type: str,
    task_type: str,
    source_true_sn: str,
    original_file: str,
) -> dict:
    out = {field: "" for field in WORK_FIELDS}
    out.update({
        "sample_id": sample_id,
        "device_id": (row.get("device_id") or "").strip(),
        "session_id": "unknown",
        "pair_id": pair_id,
        "frame_id": frame_id,
        "filename": filename,
        "region_type": region_type,
        "true_sn": source_true_sn,          # 预填，仅待确认
        "condition": (row.get("condition") or "").strip(),
        "split": "val",
        "x": "0",
        "y": "0",
        "width": "0",
        "height": "0",
        "task_type": task_type,
        "base_frame_id": base_frame_id,
        "region_status": "pending",
        "true_sn_status": "pending",
        "issue": "",
        "note": (row.get("note") or "").strip(),
        "source_photo_type": (row.get("photo_type") or "").strip(),
        "source_true_sn": source_true_sn,
        "original_file": original_file,
    })
    return out


def build_draft(
    annotations_csv: str | Path = DEFAULT_ANNOTATIONS,
    import_map_csv: str | Path = DEFAULT_IMPORT_MAP,
    out_work_csv: str | Path = DEFAULT_WORK,
    force: bool = False,
) -> dict:
    """生成工作草稿 CSV。返回统计摘要。若目标已存在且非 force，则不覆盖。"""
    out_path = Path(out_work_csv)
    if out_path.exists() and not force:
        return {
            "status": "exists",
            "message": f"{out_path} 已存在，未覆盖（保护人工标注进度）；如需重建请加 --force",
            "path": str(out_path),
        }

    ann_rows = _read_csv(annotations_csv)
    import_map = _read_import_map(import_map_csv)

    work_rows: list[dict] = []
    for row in ann_rows:
        filename = (row.get("filename") or "").strip()
        if not filename:
            continue
        stem = Path(filename).stem
        photo_type = (row.get("photo_type") or "").strip()
        source_true = (row.get("true_sn") or "").strip()
        original = import_map.get(filename, "")

        if photo_type == "dual_code":
            frame_id = f"frame_{stem}"
            pair_id = f"pair_{stem}"
            base_frame_id = frame_id  # 单帧基线：该双码照片即基准帧
            for region_type, suffix in (("printed", "prt"), ("engraved", "eng")):
                work_rows.append(_make_row(
                    sample_id=f"{stem}_{suffix}",
                    row=row, filename=filename, frame_id=frame_id,
                    pair_id=pair_id, base_frame_id=base_frame_id,
                    region_type=region_type, task_type="dual",
                    source_true_sn=source_true, original_file=original,
                ))
        elif photo_type in ("engraved_only", "printed_only"):
            region_type = "engraved" if photo_type == "engraved_only" else "printed"
            suffix = "eng" if region_type == "engraved" else "prt"
            frame_id = f"frame_{stem}"
            work_rows.append(_make_row(
                sample_id=f"{stem}_{suffix}",
                row=row, filename=filename, frame_id=frame_id,
                pair_id="", base_frame_id="",
                region_type=region_type, task_type="single",
                source_true_sn=source_true, original_file=original,
            ))
        else:
            raise ValueError(f"未知 photo_type: {photo_type!r} (file={filename})")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=WORK_FIELDS)
        writer.writeheader()
        writer.writerows(work_rows)

    # 统计
    single = sum(1 for r in work_rows if r["task_type"] == "single")
    dual = sum(1 for r in work_rows if r["task_type"] == "dual")
    dual_pairs = len({r["pair_id"] for r in work_rows if r["pair_id"]})
    return {
        "status": "created",
        "path": str(out_path),
        "total_regions": len(work_rows),
        "single_regions": single,
        "dual_regions": dual,
        "dual_tasks": dual_pairs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 ReflexID 区域标注工作草稿")
    parser.add_argument("--annotations", default=DEFAULT_ANNOTATIONS)
    parser.add_argument("--import-map", default=DEFAULT_IMPORT_MAP)
    parser.add_argument("--out", default=DEFAULT_WORK)
    parser.add_argument("--force", action="store_true", help="覆盖已存在的工作草稿")
    args = parser.parse_args(argv)

    summary = build_draft(
        args.annotations, args.import_map, args.out, force=args.force
    )
    print(f"状态: {summary['status']}")
    if summary["status"] == "created":
        print(f"工作草稿: {summary['path']}")
        print(f"总区域数: {summary['total_regions']}")
        print(f"  single 区域: {summary['single_regions']}")
        print(f"  dual 区域: {summary['dual_regions']}（{summary['dual_tasks']} 个双码任务）")
    else:
        print(summary["message"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
