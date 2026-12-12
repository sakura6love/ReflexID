"""方向校正后三分支对照 + 方向/增强贡献分解（自动方向策略，独立于真值）。

要点:
    - 自动方向策略：对每个区域试 0/90/180/270，选 **OCR 平均识别分数最高** 的方向
      （不使用真值内容）。这是"自动方向校正"，非按真值挑最佳。
    - 基线 = 0° 原图 original；对照 = 校正方向下的 original / CLAHE / gradient。
    - 贡献分解：方向贡献 = 校正original - 基线original；增强贡献 = 校正clahe/gradient - 校正original。
    - 按 region_type 分组统计；真实雕刻/印刷标签的最终归组需人工复核（本脚本按 region_type 暂分，注明）。
    - 困难包装(待核实)不在正式清单内；本脚本只评清单内样本。
"""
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

from backend.evaluation import char_error_rate, evaluate_sn
from backend.quality import load_image
from backend.sn_parse import strip_label_prefix

ANGLES = (0, 90, 180, 270)
DEFAULT_MANIFEST = "dataset/eval_device1/manifest_frozen.csv"
RAW = Path("dataset/raw")
OUTBASE = Path("dataset/eval_device1/dir_corrected")


def _rot(img, angle):
    if angle == 0:
        return img
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)


def _extract(ocr):
    if ocr.status == "error":
        return "", "", "error", 0.0
    scores = [d.score for d in ocr.detections]
    avg = sum(scores) / len(scores) if scores else 0.0
    texts = [d.text.strip() for d in ocr.detections if d.text.strip()]
    unique = list(dict.fromkeys(texts))
    if not unique:
        return "", "", "empty", avg
    if len(unique) > 1:
        return "", " | ".join(unique), "ambiguous", avg
    return strip_label_prefix(unique[0])[0], unique[0], "ok", avg


def _enhance(roi, branch):
    from backend.engraved_enhancer import _gradient_enhance

    if branch == "original":
        return roi
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    if branch == "clahe":
        enh = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    else:
        enh = _gradient_enhance(gray)
    return cv2.cvtColor(enh, cv2.COLOR_GRAY2BGR)


def _score_rec(true, pred):
    if not pred:
        return False, len(true)
    return evaluate_sn(true, pred)["is_exact"], char_error_rate(true, pred)["edit_distance"]


def _grp(recs):
    n = len(recs)
    ex = sum(1 for r in recs if r["exact"])
    ed = sum(r["edit_distance"] for r in recs)
    ch = sum(len(r["true_sn"]) for r in recs)
    return {"regions": n, "exact": ex, "accuracy": ex / n if n else 0.0,
            "cer": ed / ch if ch else 0.0}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST)
    args = ap.parse_args(argv)
    rows = list(csv.DictReader(open(args.manifest, encoding="utf-8")))
    if not rows:
        print("清单为空")
        return 1

    run = OUTBASE / datetime.now().strftime("run_%Y%m%d_%H%M%S")
    (run / "inputs").mkdir(parents=True, exist_ok=True)

    from backend.ocr_engine import get_engine

    eng = get_engine()
    eng.load()

    records = []
    for r in rows:
        img = load_image(RAW / r["filename"])
        x, y = int(r["x"]), int(r["y"])
        w, h = int(r["width"]), int(r["height"])
        roi = img[y : y + h, x : x + w]
        true = (r["true_sn"] or "").strip()

        # 自动方向：OCR 平均分最高（独立于真值）
        best = (0, -1.0, "", "", "empty")
        for ang in ANGLES:
            pr, raw, st, sc = _extract(eng.predict(_rot(roi, ang)))
            if sc > best[1]:
                best = (ang, sc, pr, raw, st)
        best_ang = best[0]

        # 基线：0° 原图
        b_pr, b_raw, b_st, _ = _extract(eng.predict(roi))
        b_exact, b_ed = _score_rec(true, b_pr)

        # 校正方向：三分支
        roi_c = _rot(roi, best_ang)
        cand = {}
        for branch in ("original", "clahe", "gradient"):
            enh = _enhance(roi_c, branch)
            ip = run / "inputs" / f"{r['sample_id']}__{best_ang}__{branch}.png"
            ok, buf = cv2.imencode(".png", enh)
            if ok:
                buf.tofile(str(ip))
            t0 = time.perf_counter()
            pr, raw, st, _ = _extract(eng.predict(enh))
            el = int((time.perf_counter() - t0) * 1000)
            ex, ed = _score_rec(true, pr)
            cand[branch] = {"predicted": pr, "raw_text": raw, "status": st,
                            "exact": ex, "edit_distance": ed, "elapsed_ms": el,
                            "input": str(ip)}

        records.append({
            "sample_id": r["sample_id"], "filename": r["filename"],
            "region_type": r.get("region_type", ""), "source_photo_type": r.get("source_photo_type", ""),
            "condition": r.get("condition", ""), "true_sn": true,
            "pair_id": r.get("pair_id", ""), "task_type": r.get("task_type", ""),
            "best_angle": best_ang, "best_score": round(best[1], 4),
            "baseline_0deg": {"predicted": b_pr, "raw_text": b_raw, "status": b_st,
                              "exact": b_exact, "edit_distance": b_ed},
            "corrected": cand,
        })

    # 汇总：整体 + 分 region_type；对每分支：整串/CER
    def summarize(pred_getter):
        recs = []
        for rec in records:
            ex, ed = pred_getter(rec)
            recs.append({"exact": ex, "edit_distance": ed, "true_sn": rec["true_sn"]})
        return _grp(recs)

    summary = {
        "run": run.name, "manifest": args.manifest, "model": eng.model_info(),
        "direction_policy": "per-region argmax(OCR avg score) over 0/90/180/270; 独立于真值",
        "note": "自动方向校正；region_type 暂作分组，真实雕刻/印刷标签需人工复核；困难包装待核实未纳入。",
        "baseline_0deg_original": summarize(
            lambda r: (r["baseline_0deg"]["exact"], r["baseline_0deg"]["edit_distance"])),
        "branches_corrected": {
            b: summarize(lambda r, b=b: (r["corrected"][b]["exact"], r["corrected"][b]["edit_distance"]))
            for b in ("original", "clahe", "gradient")
        },
        "by_region": {},
        "best_angle_distribution": {},
    }
    # 角度分布
    dist = {}
    for r in records:
        dist[str(r["best_angle"])] = dist.get(str(r["best_angle"]), 0) + 1
    summary["best_angle_distribution"] = dist
    # 分 region_type
    for rt in ("printed", "engraved"):
        subset = [r for r in records if r["region_type"] == rt]
        if not subset:
            continue
        summary["by_region"][rt] = {
            "baseline_0deg_original": _grp([{"exact": r["baseline_0deg"]["exact"],
                                             "edit_distance": r["baseline_0deg"]["edit_distance"],
                                             "true_sn": r["true_sn"]} for r in subset]),
            "corrected_original": _grp([{"exact": r["corrected"]["original"]["exact"],
                                         "edit_distance": r["corrected"]["original"]["edit_distance"],
                                         "true_sn": r["true_sn"]} for r in subset]),
            "corrected_clahe": _grp([{"exact": r["corrected"]["clahe"]["exact"],
                                      "edit_distance": r["corrected"]["clahe"]["edit_distance"],
                                      "true_sn": r["true_sn"]} for r in subset]),
            "corrected_gradient": _grp([{"exact": r["corrected"]["gradient"]["exact"],
                                         "edit_distance": r["corrected"]["gradient"]["edit_distance"],
                                         "true_sn": r["true_sn"]} for r in subset]),
        }

    # 双码任务级（校正方向）：识别层两侧正确 + 核验决策复用 fuse_dual_code（单帧->review）
    from backend.multiframe import FusionConfig, fuse_dual_code

    pairs = defaultdict(dict)
    for rec in records:
        if rec["task_type"] == "dual" and rec["pair_id"]:
            pairs[rec["pair_id"]][rec["region_type"]] = rec
    dual_summary = {}
    for b in ("original", "clahe", "gradient"):
        dt = dr = 0
        verify = {"match": 0, "mismatch": 0, "review": 0}
        for pid, sides in pairs.items():
            pkg, body = sides.get("printed"), sides.get("engraved")
            if not pkg or not body:
                continue
            dt += 1
            pk, bd = pkg["corrected"][b], body["corrected"][b]
            pkg_ok = bool(pk["predicted"]) and evaluate_sn(pkg["true_sn"], pk["predicted"])["is_exact"]
            body_ok = bool(bd["predicted"]) and evaluate_sn(body["true_sn"], bd["predicted"])["is_exact"]
            if pkg_ok and body_ok:
                dr += 1
            dual = fuse_dual_code(
                [(pid + "_p", pk["predicted"], 0.0, None)],
                [(pid + "_b", bd["predicted"], 0.0, None)], FusionConfig())
            verify[dual["decision"]] += 1
        dual_summary[b] = {"dual_tasks": dt, "dual_recognition_success": dr,
                           "verification_decisions": verify}
    summary["dual"] = dual_summary

    (run / "per_region.csv").write_text("", encoding="utf-8")  # 占位避免空目录
    with open(run / "per_region.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_id", "region_type", "condition", "true_sn", "best_angle",
                    "base_exact", "base_ed", "orig_exact", "orig_ed",
                    "clahe_exact", "clahe_ed", "grad_exact", "grad_ed"])
        for r in records:
            c = r["corrected"]
            w.writerow([r["sample_id"], r["region_type"], r["condition"], r["true_sn"],
                        r["best_angle"], r["baseline_0deg"]["exact"], r["baseline_0deg"]["edit_distance"],
                        c["original"]["exact"], c["original"]["edit_distance"],
                        c["clahe"]["exact"], c["clahe"]["edit_distance"],
                        c["gradient"]["exact"], c["gradient"]["edit_distance"]])
    (run / "summary.json").write_text(
        json.dumps({"summary": summary, "records": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("运行目录:", run)
    print("角度分布:", dist)
    bb = summary["baseline_0deg_original"]
    print(f"基线(0°原图): 整串 {bb['exact']}/{bb['regions']} CER {bb['cer']:.4f}")
    for b, s in summary["branches_corrected"].items():
        print(f"校正+{b}: 整串 {s['exact']}/{s['regions']} CER {s['cer']:.4f}")
    for rt, g in summary["by_region"].items():
        print(f"  [{rt}] 基线 {g['baseline_0deg_original']['exact']}/{g['baseline_0deg_original']['regions']}"
              f" CER {g['baseline_0deg_original']['cer']:.3f} -> 校正orig "
              f"{g['corrected_original']['exact']}/{g['corrected_original']['regions']}"
              f" CER {g['corrected_original']['cer']:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
