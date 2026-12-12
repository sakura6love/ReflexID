"""多分支 OCR 评测：original / CLAHE / gradient，同清单、同区域、同模型、同解析规则。

原则:
    - 各分支独立报告，不依据真值挑选最佳分支；不用合成图。
    - 保存每区域每分支实际送入 OCR 的输入图、raw_text、解析后 SN。
    - 按 包装(printed) / 机身(engraved) / 机身近照(engraved_only) / 双码同框 分别统计，
      不把近照与同框当作受控距离实验。
    - 结果写入新的带运行编号目录，不覆盖旧 pilot。

用法:
    python scripts/build_eval_manifest.py       # 先冻结清单
    python scripts/eval_variants.py             # 读取 dataset/eval_device1/manifest_frozen.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.getcwd())

import cv2

from backend.evaluation import char_error_rate, evaluate_sn, evaluate_dual_code
from backend.quality import load_image
from backend.sn_parse import strip_label_prefix

BRANCHES = ("original", "clahe", "gradient")
DEFAULT_MANIFEST = "dataset/eval_device1/manifest_frozen.csv"
DEFAULT_RAW = "dataset/raw"
DEFAULT_OUT = "dataset/eval_device1"


def _enhance(roi_bgr, branch: str):
    if branch == "original":
        return roi_bgr
    gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    if branch == "clahe":
        enh = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    elif branch == "gradient":
        from backend.engraved_enhancer import _gradient_enhance

        enh = _gradient_enhance(gray)
    else:
        raise ValueError(f"未知分支: {branch}")
    return cv2.cvtColor(enh, cv2.COLOR_GRAY2BGR)


def _extract_pred(ocr_result) -> tuple[str, str, str]:
    if ocr_result.status == "error":
        return "", "", "error"
    texts = [d.text.strip() for d in ocr_result.detections if d.text.strip()]
    unique = list(dict.fromkeys(texts))
    if not unique:
        return "", "", "empty"
    if len(unique) > 1:
        return "", " | ".join(unique), "ambiguous"
    stripped, _ = strip_label_prefix(unique[0])
    return stripped, unique[0], "ok"


def _read_csv(path: Path) -> list[dict]:
    with open(path, "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _grp(records: list[dict]) -> dict:
    n = len(records)
    exact = sum(1 for r in records if r["is_exact"])
    ed = sum(r["edit_distance"] for r in records)
    chars = sum(len(r["true_sn"]) for r in records)
    return {
        "regions": n,
        "exact": exact,
        "accuracy": exact / n if n else 0.0,
        "cer": ed / chars if chars else 0.0,
        "run_errors": sum(1 for r in records if r["status"] == "error"),
        "elapsed_ms_total": sum(r["elapsed_ms"] for r in records),
    }


def run_branch(engine, rows, raw_dir: Path, branch: str, inputs_dir: Path) -> dict:
    inputs_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for r in rows:
        filename = r["filename"]
        true_sn = (r.get("true_sn") or "").strip()
        input_path = inputs_dir / f"{branch}__{r['sample_id']}.png"
        pred, raw_text, status = "", "", "error"
        elapsed_ms = 0
        try:
            img = load_image(raw_dir / filename)
            x, y = int(r["x"]), int(r["y"])
            w, h = int(r["width"]), int(r["height"])
            roi = img[y : y + h, x : x + w]
            enhanced = _enhance(roi, branch)
            ok, buf = cv2.imencode(".png", enhanced)
            if ok:
                buf.tofile(str(input_path))  # 实际送入 OCR 的图
            t0 = time.perf_counter()
            ocr = engine.predict(enhanced)
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            pred, raw_text, status = _extract_pred(ocr)
        except Exception:  # noqa: BLE001
            status = "error"
            pred = ""
            raw_text = ""
            elapsed_ms = 0

        ed = len(true_sn)
        is_exact = False
        if pred:
            is_exact = evaluate_sn(true_sn, pred)["is_exact"]
            ed = char_error_rate(true_sn, pred)["edit_distance"]

        records.append({
            "sample_id": r["sample_id"], "filename": filename,
            "region_type": r.get("region_type", ""),
            "source_photo_type": r.get("source_photo_type", ""),
            "condition": r.get("condition", ""),
            "task_type": r.get("task_type", ""), "pair_id": r.get("pair_id", ""),
            "hard_sample": r.get("hard_sample", ""), "truth_source": r.get("truth_source", ""),
            "true_sn": true_sn, "raw_text": raw_text, "predicted": pred,
            "status": status, "edit_distance": ed, "is_exact": is_exact,
            "elapsed_ms": elapsed_ms, "branch": branch,
            "input_image": str(input_path),
        })

    # 分组
    groups = {
        "printed": _grp([r for r in records if r["region_type"] == "printed"]),
        "engraved": _grp([r for r in records if r["region_type"] == "engraved"]),
        "机身近照(engraved_only)": _grp([
            r for r in records
            if r["source_photo_type"] == "engraved_only" and r["region_type"] == "engraved"
        ]),
        "双码同框机身(dual.engraved)": _grp([
            r for r in records
            if r["source_photo_type"] == "dual_code" and r["region_type"] == "engraved"
        ]),
        "双码同框包装(dual.printed)": _grp([
            r for r in records
            if r["source_photo_type"] == "dual_code" and r["region_type"] == "printed"
        ]),
    }

    # 双码任务级：识别层与核验决策分开；核验决策复用 fuse_dual_code（单帧 -> review）
    from backend.multiframe import FusionConfig, fuse_dual_code

    pairs: dict[str, dict] = defaultdict(dict)
    for rec in records:
        if rec["task_type"] == "dual" and rec["pair_id"]:
            pairs[rec["pair_id"]][rec["region_type"]] = rec
    dtotal = drecog = 0
    raw_disagree = 0
    verify = {"match": 0, "mismatch": 0, "review": 0}
    for pid, sides in pairs.items():
        pkg, body = sides.get("printed"), sides.get("engraved")
        if not pkg or not body:
            continue
        dtotal += 1
        pkg_ok = bool(pkg["predicted"]) and evaluate_sn(
            pkg["true_sn"], pkg["predicted"])["is_exact"]
        body_ok = bool(body["predicted"]) and evaluate_sn(
            body["true_sn"], body["predicted"])["is_exact"]
        if pkg_ok and body_ok:
            drecog += 1
        # 原始预测是否不一致（仅记录，不等同核验错配）
        if pkg["predicted"] and body["predicted"] and pkg["predicted"] != body["predicted"]:
            raw_disagree += 1
        # 正式核验决策：单帧证据各一条 -> fuse_dual_code（单帧一般 review）
        dual = fuse_dual_code(
            [(f"{pid}_pkg", pkg["predicted"], 0.0, None)],
            [(f"{pid}_body", body["predicted"], 0.0, None)],
            FusionConfig(),
        )
        verify[dual["decision"]] += 1

    overall = _grp(records)
    overall.update({
        "dual_tasks": dtotal,
        "dual_recognition_success": drecog,
        "dual_recognition_accuracy": drecog / dtotal if dtotal else 0.0,
        "dual_verification_decisions": verify,
        "raw_prediction_disagreement": raw_disagree,
        "groups": groups,
    })
    return {"branch": branch, "records": records, "summary": overall}


def _new_run_dir(base: Path) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    rid = datetime.now().strftime("run_%Y%m%d_%H%M%S")
    run = base / rid
    i = 1
    while run.exists():
        run = base / f"{rid}_{i}"
        i += 1
    run.mkdir(parents=True)
    return run


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="original/CLAHE/gradient 多分支 OCR 评测")
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST)
    ap.add_argument("--raw-dir", default=DEFAULT_RAW)
    ap.add_argument("--out-dir", default=DEFAULT_OUT)
    ap.add_argument("--run-id", default=None)
    args = ap.parse_args(argv)

    rows = _read_csv(Path(args.manifest))
    if not rows:
        print("清单为空")
        return 1
    raw_dir = Path(args.raw_dir)
    base = Path(args.out_dir)
    run_dir = base / args.run_id if args.run_id else _new_run_dir(base)
    run_dir.mkdir(parents=True, exist_ok=True)
    inputs_root = run_dir / "inputs"

    from backend.ocr_engine import get_engine

    engine = get_engine()
    engine.load()

    manifest = {
        "run_id": run_dir.name,
        "manifest": args.manifest,
        "model": engine.model_info(),
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "branches": {},
        "note": "各分支独立；不依真值挑选最佳；近照与同框分组报告，非受控距离实验。",
    }
    for branch in BRANCHES:
        res = run_branch(engine, rows, raw_dir, branch, inputs_root)
        csv_path = run_dir / f"eval_{branch}.csv"
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(res["records"][0].keys()))
            w.writeheader()
            w.writerows(res["records"])
        manifest["branches"][branch] = res["summary"]
        s = res["summary"]
        print(f"[{branch}] 区域{s['regions']} 整串{s['exact']}/{s['regions']} "
              f"CER{s['cer']:.4f} 错误{s['run_errors']} "
              f"双码识别{s['dual_recognition_success']}/{s['dual_tasks']} "
              f"核验{s['dual_verification_decisions']}")

    (run_dir / "summary.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("结果目录:", run_dir)
    print("汇总:", run_dir / "summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
