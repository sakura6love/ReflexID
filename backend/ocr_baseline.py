"""基线评测数据流。

从项目根目录运行的命令行入口:
    python -m backend.ocr_baseline --annotations dataset/annotations.csv --raw-dir dataset/raw --output dataset/results/baseline_ocr.csv

统一读取 dataset/annotations.csv。现有空 labels.csv 已弃用（在文档中注明）。

标注字段:
    sample_id,device_id,session_id,pair_id,frame_id,filename,
    region_type,true_sn,condition,split,x,y,width,height

评测要求:
    1. 先验证标注。空真值、非法类型、非法坐标或重复记录必须报告。
    2. 缺失图片、解码失败、推理失败保留结果行，计入端到端失败分母（含 CER）。
    3. 空数据集明确报错，不输出 0%/100%。
    4. 固定结果字段，不推断输出格式。
    5. 写入前创建目录，保存 raw_text、prediction、status、error、耗时、is_exact。
    6. 保存模型、版本、参数、清单摘要和策略。
    7. 统计准确率报告分子分母，同时报告运行错误数。
    8. CER = 总编辑距离 / 总真值字符数（缺失/异常行按真值全长计入编辑距离）。

双码指标按任务（pair_id）计算，不把两个区域或所有帧各算一次任务。
只有两侧分别整串正确，才是双码同时正确。
双码两侧的最终预测由不接触真值的融合算法生成（不按真值挑选"最佳帧"）。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .evaluation import (
    SNPolicy,
    char_error_rate,
    evaluate_sn,
    normalize_sn,
    policy_to_dict,
)

# 标注字段定义
ANNOTATION_FIELDS = [
    "sample_id",
    "device_id",
    "session_id",
    "pair_id",
    "frame_id",
    "filename",
    "region_type",
    "true_sn",
    "condition",
    "split",
    "x",
    "y",
    "width",
    "height",
    "task_type",
    "base_frame_id",
]

# 固定结果字段（不推断）
RESULT_FIELDS = [
    "sample_id",
    "device_id",
    "session_id",
    "pair_id",
    "frame_id",
    "filename",
    "region_type",
    "condition",
    "split",
    "true_sn",
    "predicted_sn",
    "raw_text",
    "status",
    "error_type",
    "error_message",
    "is_exact",
    "edit_distance",
    "cer",
    "elapsed_ms",
    "image_exists",
    "task_type",
]

VALID_REGION_TYPES = {"engraved", "printed"}
VALID_SPLITS = {"train", "val", "test"}


@dataclass
class AnnotationError:
    sample_id: str
    field: str
    message: str


def validate_annotations(
    rows: list[dict],
    policy: SNPolicy = SNPolicy(),
) -> list[AnnotationError]:
    """验证标注完整性。返回错误列表（空表示通过）。

    除基础字段校验外，还检查:
        - 同一 pair_id（双码任务）同一 region_type 的规范化真值必须一致，
          否则报真值冲突（避免被最后一行静默覆盖）；
        - 同一 pair_id 必须归属同一设备与会话（避免不同会话混组）；
        - task_type 仅允许空 / single / dual。
    """
    errors: list[AnnotationError] = []
    seen_sample_ids: set[str] = set()
    # 检查跨集合泄漏：同一 device_id 不能出现在多个 split
    device_splits: dict[str, set[str]] = defaultdict(set)
    session_splits: dict[str, set[str]] = defaultdict(set)
    # pair_id -> region_type -> {规范化真值: [sample_id, ...]}
    pair_true_values: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(
        lambda: defaultdict(list)
    )
    pair_devices: dict[str, set[str]] = defaultdict(set)
    pair_sessions: dict[str, set[str]] = defaultdict(set)
    pair_task_types: dict[str, set[str]] = defaultdict(set)
    valid_task_types = {"", "single", "dual"}

    for row in rows:
        sid = row.get("sample_id", "")

        # 重复 sample_id
        if sid in seen_sample_ids:
            errors.append(AnnotationError(sid, "sample_id", "重复 sample_id"))
        seen_sample_ids.add(sid)

        # 空真值
        true_sn = row.get("true_sn", "").strip()
        if not true_sn:
            errors.append(AnnotationError(sid, "true_sn", "真值为空"))

        # 非法 region_type
        rt = row.get("region_type", "").strip()
        if rt not in VALID_REGION_TYPES:
            errors.append(
                AnnotationError(sid, "region_type", f"非法类型: {rt}")
            )

        # 非法 split
        split = row.get("split", "").strip()
        if split and split not in VALID_SPLITS:
            errors.append(AnnotationError(sid, "split", f"非法 split: {split}"))

        # 非法 task_type
        task_type = row.get("task_type", "").strip()
        if task_type not in valid_task_types:
            errors.append(
                AnnotationError(sid, "task_type", f"非法 task_type: {task_type}")
            )

        # 坐标校验：要么全空（整图/已裁剪），要么全部提供且合法
        coord_vals = [row.get(f, "").strip() for f in ("x", "y", "width", "height")]
        provided = [v for v in coord_vals if v]
        if provided and len(provided) != 4:
            errors.append(
                AnnotationError(sid, "coord", "坐标需全部提供或全部留空")
            )
        for coord_field, val in zip(("x", "y", "width", "height"), coord_vals):
            if not val:
                continue
            try:
                n = int(val)
            except ValueError:
                errors.append(
                    AnnotationError(sid, coord_field, f"非整数: {val}")
                )
                continue
            if coord_field in ("width", "height") and n <= 0:
                errors.append(AnnotationError(sid, coord_field, f"非正数: {n}"))
            if coord_field in ("x", "y") and n < 0:
                errors.append(AnnotationError(sid, coord_field, f"负数: {n}"))

        # 记录 device/session -> split
        did = row.get("device_id", "").strip()
        sess = row.get("session_id", "").strip()
        if did and split:
            device_splits[did].add(split)
        if sess and split:
            session_splits[sess].add(split)

        # 双码任务校验与一致性收集（仅当 pair_id 非空）
        pid = row.get("pair_id", "").strip()
        if task_type == "dual" and not pid:
            errors.append(
                AnnotationError(sid, "pair_id", "task_type=dual 但 pair_id 为空")
            )
        if pid:
            if task_type:
                pair_task_types[pid].add(task_type)
            if true_sn and rt in VALID_REGION_TYPES:
                norm = normalize_sn(true_sn, policy)
                pair_true_values[(pid, rt)][norm].append(sid)
            if did:
                pair_devices[pid].add(did)
            if sess:
                pair_sessions[pid].add(sess)

    # 跨集合泄漏
    for did, splits in device_splits.items():
        if len(splits) > 1:
            errors.append(
                AnnotationError(
                    did, "device_id", f"跨集合泄漏: splits={sorted(splits)}"
                )
            )
    for sess, splits in session_splits.items():
        if len(splits) > 1:
            errors.append(
                AnnotationError(
                    sess, "session_id", f"跨集合泄漏: splits={sorted(splits)}"
                )
            )

    # 同一任务同一侧真值冲突
    for (pid, rt), norm_map in pair_true_values.items():
        if len(norm_map) > 1:
            detail = "; ".join(
                f"{val!r} 来自 {sids}" for val, sids in norm_map.items()
            )
            errors.append(
                AnnotationError(
                    pid, "true_sn", f"任务 {pid} 侧 {rt} 真值冲突: {detail}"
                )
            )

    # 同一任务跨设备/会话混组
    for pid, devices in pair_devices.items():
        if len(devices) > 1:
            errors.append(
                AnnotationError(
                    pid, "device_id", f"任务 {pid} 归属多个设备: {sorted(devices)}"
                )
            )
    for pid, sessions in pair_sessions.items():
        if len(sessions) > 1:
            errors.append(
                AnnotationError(
                    pid, "session_id", f"任务 {pid} 归属多个会话: {sorted(sessions)}"
                )
            )

    # 同一任务的 task_type 必须一致
    for pid, task_types in pair_task_types.items():
        if len(task_types) > 1:
            errors.append(
                AnnotationError(
                    pid, "task_type", f"任务 {pid} task_type 不一致: {sorted(task_types)}"
                )
            )

    return errors


def _parse_region(row: dict) -> tuple[int, int, int, int] | None:
    """解析区域坐标，全缺则返回 None。"""
    vals = []
    for f in ("x", "y", "width", "height"):
        v = row.get(f, "").strip()
        if not v:
            return None
        vals.append(int(v))
    return tuple(vals)  # type: ignore[return-value]


def run_baseline(
    annotations_csv: str | os.PathLike,
    raw_dir: str | os.PathLike,
    output_csv: str | os.PathLike,
    policy: SNPolicy = SNPolicy(),
    predict_fn: Any = None,
    dual_mode: str = "single_frame",
    dual_config: Any = None,
) -> dict:
    """运行基线评测。

    参数:
        annotations_csv: 标注 CSV 路径。
        raw_dir: 原始图片目录。
        output_csv: 输出结果 CSV 路径。
        policy: SN 规范化策略。
        predict_fn: 预测函数 (image_path, region) -> SNExtractionResult。
                    None 时不做真实推理（仅校验标注和图片存在性）。

    返回:
        统计摘要字典。
    """
    annotations_path = Path(annotations_csv)
    raw_path = Path(raw_dir)
    output_path = Path(output_csv)

    # 读取标注
    with open(annotations_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    if not rows:
        raise ValueError("数据集为空，无法评测")

    # 验证标注
    ann_errors = validate_annotations(rows, policy)
    if ann_errors:
        print("标注校验错误:", file=sys.stderr)
        for e in ann_errors:
            print(f"  [{e.sample_id}] {e.field}: {e.message}", file=sys.stderr)
        return {
            "status": "annotation_error",
            "annotation_errors": [
                f"[{e.sample_id}] {e.field}: {e.message}" for e in ann_errors
            ],
            "total": len(rows),
        }

    # 准备输出目录
    output_path.parent.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    total = 0
    exact_count = 0
    run_errors = 0
    total_edit = 0
    total_true_chars = 0
    missing_images = 0

    for row in rows:
        total += 1
        sid = row["sample_id"]
        filename = row["filename"]
        true_sn = row["true_sn"].strip()
        region_type = row.get("region_type", "").strip()
        condition = row.get("condition", "").strip()
        split = row.get("split", "").strip()

        img_path = raw_path / filename
        image_exists = img_path.exists()

        result_row = {field: "" for field in RESULT_FIELDS}
        result_row.update({
            "sample_id": sid,
            "device_id": row.get("device_id", ""),
            "session_id": row.get("session_id", ""),
            "pair_id": row.get("pair_id", ""),
            "frame_id": row.get("frame_id", ""),
            "filename": filename,
            "region_type": region_type,
            "condition": condition,
            "split": split,
            "true_sn": true_sn,
            "image_exists": str(image_exists),
            "task_type": row.get("task_type", "").strip(),
            "base_frame_id": row.get("base_frame_id", "").strip(),
        })

        expected = normalize_sn(true_sn, policy)
        n_chars = len(expected)

        # 默认最坏情况：无预测/异常时编辑距离 = 真值长度
        predicted = ""
        raw_text = ""
        status = "skipped"
        error_type = ""
        error_message = ""
        elapsed_ms = 0
        ed = n_chars
        is_exact = False

        if not image_exists:
            missing_images += 1
            run_errors += 1
            status = "error"
            error_type = "FileNotFoundError"
            error_message = f"图片不存在: {filename}"
        elif predict_fn is not None:
            region = _parse_region(row)
            start = time.perf_counter()
            try:
                sn_result = predict_fn(str(img_path), region)
                elapsed_ms = int((time.perf_counter() - start) * 1000)
                predicted = sn_result.predicted_sn
                raw_text = " | ".join(sn_result.raw_texts)
                status = sn_result.status
                if status == "error":
                    run_errors += 1
                    error_type = sn_result.error_type
                    error_message = sn_result.error_message
            except Exception as e:  # noqa: BLE001 - 推理异常保留结果行
                elapsed_ms = int((time.perf_counter() - start) * 1000)
                run_errors += 1
                status = "error"
                error_type = type(e).__name__
                error_message = str(e)
                predicted = ""
        else:
            status = "skipped"

        # ---- 统一评测出口：所有行（含缺失/异常/空预测）都经过这里计算 ed / is_exact ----
        if predicted:
            ev = evaluate_sn(true_sn, predicted, policy)
            cer_info = char_error_rate(true_sn, predicted, policy)
            is_exact = ev["is_exact"]
            ed = cer_info["edit_distance"]
        else:
            is_exact = False
            ed = n_chars
            if status not in ("error", "skipped"):
                status = "no_prediction"

        # ---- 统一统计累加（任何分支都不跳过累加）----
        total_true_chars += n_chars
        total_edit += ed
        if is_exact:
            exact_count += 1

        result_row.update({
            "predicted_sn": predicted,
            "raw_text": raw_text,
            "status": status,
            "error_type": error_type,
            "error_message": error_message,
            "is_exact": str(is_exact),
            "edit_distance": str(ed),
            "cer": f"{(ed / n_chars) if n_chars else 1.0:.6f}",
            "elapsed_ms": str(elapsed_ms),
        })
        results.append(result_row)

    # 写入结果
    with open(output_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=RESULT_FIELDS, extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(results)

    # 双码指标按双码任务计算（复用实际融合入口，不接触真值选择帧）
    dual_stats = _compute_dual_code_stats(
        results, policy, raw_path, dual_mode, dual_config
    )

    # 统计
    accuracy = exact_count / total if total > 0 else 0.0
    cer_overall = total_edit / total_true_chars if total_true_chars > 0 else 0.0

    summary = {
        "status": "ok",
        "total": total,
        "exact_count": exact_count,
        "accuracy_numerator": exact_count,
        "accuracy_denominator": total,
        "accuracy": accuracy,
        "run_errors": run_errors,
        "missing_images": missing_images,
        "cer_total_edit": total_edit,
        "cer_total_true_chars": total_true_chars,
        "cer_overall": cer_overall,
        "dual_code": dual_stats,
        "policy": policy_to_dict(policy),
        "output_csv": str(output_path),
    }

    _save_metadata(output_path, summary, policy, predict_fn is not None)

    return summary


def _normalize_pair(value: str, policy: SNPolicy) -> str:
    """对双码真值/预测做规范化（空值返回空串）。"""
    if not value:
        return ""
    return normalize_sn(value, policy)


def _compute_dual_code_stats(
    results: list[dict],
    policy: SNPolicy,
    raw_dir: str | os.PathLike,
    dual_mode: str,
    dual_config: Any,
) -> dict:
    """按双码任务计算指标。

    关键约束:
        - 仅纳入 task_type == "dual" 的任务（不凭 pair_id 存在就纳入）。
        - 单帧模式: 在读预测前确定唯一基准 frame_id（标注 base_frame_id 或任务唯一帧），
          包装和机身都只用该帧，空预测不跳过换帧；多帧且未指定基准帧时报错。
        - 多帧模式: 每侧经内容去重 + 融合 accepted 后得到最终预测（独立统计）。
        - 核验决策复用 fuse_dual_code，并传入原始图像内容去重。
        - 缺一侧任务保留分母（recognition 未成功，verification 计为 review）。
    """
    from .multiframe import (
        FusionConfig,
        collect_evidence,
        fuse_candidates,
        fuse_dual_code,
    )
    from .quality import load_image

    if dual_config is None:
        dual_config = FusionConfig()
    raw_path = Path(raw_dir)

    def _img_for(row: dict):
        """读取原始图像用于内容身份（缺失/不可读返回 None，此时仅按 frame_id 去重）。"""
        if str(row.get("image_exists", "")).lower() != "true":
            return None
        try:
            return load_image(raw_path / row.get("filename", ""))
        except Exception:  # noqa: BLE001
            return None

    # 仅收集 task_type == "dual" 的任务
    tasks: dict[str, dict[str, list[tuple]]] = {}
    task_true: dict[str, dict[str, str]] = {}
    task_base: dict[str, str] = {}
    for r in results:
        if str(r.get("task_type", "")).strip() != "dual":
            continue
        pid = r.get("pair_id", "")
        rt = r.get("region_type", "")
        if not pid or rt not in VALID_REGION_TYPES:
            continue
        t = tasks.setdefault(pid, {"printed": [], "engraved": []})
        task_true.setdefault(pid, {})[rt] = r.get("true_sn", "")
        base = str(r.get("base_frame_id", "")).strip()
        if base and pid not in task_base:
            task_base[pid] = base
        t[rt].append((
            r.get("frame_id", "") or r.get("sample_id", ""),
            r.get("predicted_sn", "") or "",
            0.0,
            _img_for(r),
        ))

    def _resolve_base_frame(pid: str, t: dict) -> str:
        """单帧模式：在读预测前确定唯一基准 frame_id。"""
        if pid in task_base:
            return task_base[pid]
        frame_ids: set[str] = set()
        for side in ("printed", "engraved"):
            for fid, _pred, _score, _img in t[side]:
                frame_ids.add(fid)
        if len(frame_ids) == 1:
            return next(iter(frame_ids))
        raise ValueError(
            f"单帧模式下任务 {pid} 含多个 frame_id {sorted(frame_ids)} 且未用 "
            f"base_frame_id 指定基准帧；请改用 multi_frame 模式或标注基准帧"
        )

    def _single_side(rows: list[tuple], base_fid: str) -> tuple[str, bool]:
        """单帧模式：只取基准帧该侧预测，空预测不换帧。"""
        for fid, pred, _score, _img in rows:
            if fid == base_fid:
                return pred, bool(pred)
        return "", False

    def _multi_side(rows: list[tuple]) -> tuple[str, bool]:
        """多帧模式：内容去重 + 融合 accepted。"""
        evidences = collect_evidence(rows)
        nonempty = [e for e in evidences if e.candidate]
        if not nonempty:
            return "", False
        fusion = fuse_candidates(evidences, dual_config)
        if fusion.status == "accepted":
            return fusion.final_candidate, True
        return "", False

    dual_total = 0
    recognition_success = 0
    decisions = {"match": 0, "mismatch": 0, "review": 0}

    for pid, t in tasks.items():
        dual_total += 1
        if dual_mode == "single_frame":
            base_fid = _resolve_base_frame(pid, t)
            pkg_pred, pkg_ok = _single_side(t["printed"], base_fid)
            body_pred, body_ok = _single_side(t["engraved"], base_fid)
            # 核验沿用实际决策函数：用基准帧两侧构造单帧证据（单帧通常 review）
            pkg_verify = [(base_fid, pkg_pred, 0.0, None)]
            body_verify = [(base_fid, body_pred, 0.0, None)]
        else:
            pkg_pred, pkg_ok = _multi_side(t["printed"])
            body_pred, body_ok = _multi_side(t["engraved"])
            pkg_verify = t["printed"]
            body_verify = t["engraved"]

        pkg_true = task_true[pid].get("printed", "")
        body_true = task_true[pid].get("engraved", "")
        pkg_correct = (
            pkg_ok and bool(pkg_true)
            and _normalize_pair(pkg_pred, policy) == _normalize_pair(pkg_true, policy)
        )
        body_correct = (
            body_ok and bool(body_true)
            and _normalize_pair(body_pred, policy) == _normalize_pair(body_true, policy)
        )
        if pkg_correct and body_correct:
            recognition_success += 1

        dual = fuse_dual_code(pkg_verify, body_verify, dual_config)
        decisions[dual["decision"]] += 1

    return {
        "mode": dual_mode,
        "config": {
            "min_support_frames": dual_config.min_support_frames,
            "min_consensus_ratio": dual_config.min_consensus_ratio,
            "zero_weight_policy": dual_config.zero_weight_policy,
        },
        "dual_total": dual_total,
        "recognition_success": recognition_success,
        "recognition_accuracy": (
            recognition_success / dual_total if dual_total else 0.0
        ),
        "verification_decisions": decisions,
        "verification_accepted": decisions["match"] + decisions["mismatch"],
    }


def _save_metadata(
    output_path: Path,
    summary: dict,
    policy: SNPolicy,
    has_predict: bool,
) -> None:
    """保存运行元数据 JSON。"""
    meta = {
        "python_version": sys.version,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "policy": policy_to_dict(policy),
        "has_predict_fn": has_predict,
        "summary": {k: v for k, v in summary.items() if k != "output_csv"},
    }
    meta_path = output_path.with_suffix(".meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ReflexID 基线评测")
    parser.add_argument(
        "--annotations",
        default="dataset/annotations.csv",
        help="标注 CSV 路径",
    )
    parser.add_argument(
        "--raw-dir",
        default="dataset/raw",
        help="原始图片目录",
    )
    parser.add_argument(
        "--output",
        default="dataset/results/baseline_ocr.csv",
        help="输出结果 CSV 路径",
    )
    parser.add_argument("--case-insensitive", action="store_true")
    parser.add_argument("--remove-internal-spaces", action="store_true")
    parser.add_argument("--remove-hyphens", action="store_true")
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="不加载 OCR 引擎，仅校验标注和图片存在性",
    )
    parser.add_argument(
        "--dual-mode",
        choices=["single_frame", "multi_frame"],
        default="single_frame",
        help="双码核验模式：single_frame 仅统计单帧识别准确率，multi_frame 做多帧核验",
    )
    parser.add_argument("--dual-min-support", type=int, default=2)
    parser.add_argument("--dual-min-consensus", type=float, default=0.6)
    args = parser.parse_args(argv)

    policy = SNPolicy(
        case_sensitive=not args.case_insensitive,
        remove_internal_spaces=args.remove_internal_spaces,
        remove_hyphens=args.remove_hyphens,
    )

    predict_fn = None
    if not args.no_ocr:
        from .ocr_engine import get_engine
        from .sn_extractor import extract_sn_from_region

        engine = get_engine()
        engine.load()

        def predict_fn(image_path: str, region):
            return extract_sn_from_region(engine, image_path, region)

    from .multiframe import FusionConfig

    dual_config = FusionConfig(
        min_support_frames=args.dual_min_support,
        min_consensus_ratio=args.dual_min_consensus,
    )

    summary = run_baseline(
        annotations_csv=args.annotations,
        raw_dir=args.raw_dir,
        output_csv=args.output,
        policy=policy,
        predict_fn=predict_fn,
        dual_mode=args.dual_mode,
        dual_config=dual_config,
    )

    print("=" * 60)
    print("ReflexID 基线评测结果")
    print("=" * 60)

    if summary["status"] == "annotation_error":
        print(f"标注校验失败，共 {len(summary['annotation_errors'])} 个错误:")
        for e in summary["annotation_errors"]:
            print(f"  {e}")
        return 1

    print(f"总数: {summary['total']}")
    print(
        f"整串准确: {summary['exact_count']}/{summary['accuracy_denominator']}"
        f" = {summary['accuracy']:.2%}"
    )
    print(f"运行错误数: {summary['run_errors']}")
    print(f"缺失图片数: {summary['missing_images']}")
    print(
        f"字符错误率(CER): {summary['cer_total_edit']}"
        f"/{summary['cer_total_true_chars']}"
        f" = {summary['cer_overall']:.4f}"
    )
    dual = summary["dual_code"]
    print(
        f"双码模式: {dual['mode']} 阈值={dual['config']} "
        f"任务数={dual['dual_total']}"
    )
    print(
        f"双码识别(两侧均正确): {dual['recognition_success']}/{dual['dual_total']}"
        f" = {dual['recognition_accuracy']:.2%}"
    )
    print(f"双码核验决策分布: {dual.get('verification_decisions', {})}")
    print(f"结果已保存: {summary['output_csv']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
