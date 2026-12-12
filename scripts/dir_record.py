"""方向记录：为每个区域保存 0/90/180/270 四方向候选、分数、选中方向、选择规则与冲突复核。

口径:
    - 选择规则（独立于真值）: selected = argmax(OCR 平均识别分)，分数仅作选择依据，**不等于正确概率**。
    - "任一方向命中真值" 仅作**诊断上限**，不是系统准确率。
    - 冲突/证据不足 -> needs_review：top2 分数差 < 0.03，或 选中方向错但存在命中方向。
"""
import csv
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.getcwd())

import cv2

from backend.evaluation import char_error_rate, evaluate_sn
from backend.quality import load_image
from backend.sn_parse import strip_label_prefix

MANIFEST = "dataset/eval_device1/manifest_frozen.csv"
RAW = Path("dataset/raw")
OUT = Path("dataset/eval_device1/dir_record")
ANGLES = (0, 90, 180, 270)
GAP_THRESH = 0.03


def _rot(im, a):
    if a == 0:
        return im
    if a == 90:
        return cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
    if a == 180:
        return cv2.rotate(im, cv2.ROTATE_180)
    return cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)


def _extract(ocr):
    if ocr.status == "error":
        return "", "", "error", 0.0
    sc = [d.score for d in ocr.detections]
    avg = sum(sc) / len(sc) if sc else 0.0
    texts = [d.text.strip() for d in ocr.detections if d.text.strip()]
    u = list(dict.fromkeys(texts))
    if not u:
        return "", "", "empty", avg
    if len(u) > 1:
        return "", " | ".join(u), "ambiguous", avg
    return strip_label_prefix(u[0])[0], u[0], "ok", avg


def main():
    rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8")))
    (OUT / "crops").mkdir(parents=True, exist_ok=True)
    from backend.ocr_engine import get_engine

    eng = get_engine()
    eng.load()

    recs = []
    for r in rows:
        img = load_image(RAW / r["filename"])
        x, y, w, h = int(r["x"]), int(r["y"]), int(r["width"]), int(r["height"])
        roi = img[y : y + h, x : x + w]
        true = (r["true_sn"] or "").strip()
        ang_data = {}
        for a in ANGLES:
            rim = _rot(roi, a)
            p = OUT / "crops" / f"{r['sample_id']}__{a:03d}.png"
            ok, buf = cv2.imencode(".png", rim)
            if ok:
                buf.tofile(str(p))
            t0 = time.perf_counter()
            ocr = eng.predict(rim)
            el = int((time.perf_counter() - t0) * 1000)
            pred, raw, st, sc = _extract(ocr)
            ex = bool(pred) and evaluate_sn(true, pred)["is_exact"]
            ed = char_error_rate(true, pred)["edit_distance"] if pred else len(true)
            ang_data[str(a)] = {"raw_text": raw, "predicted": pred, "status": st,
                                "score": round(sc, 4), "exact": ex, "edit_distance": ed,
                                "elapsed_ms": el, "crop": str(p)}
        scores_sorted = sorted((ang_data[str(a)]["score"] for a in ANGLES), reverse=True)
        gap = scores_sorted[0] - scores_sorted[1] if len(scores_sorted) > 1 else 0.0
        sel = max(ANGLES, key=lambda a: ang_data[str(a)]["score"])
        sel_exact = ang_data[str(sel)]["exact"]
        true_exact_angles = [str(a) for a in ANGLES if ang_data[str(a)]["exact"]]
        any_exact = bool(true_exact_angles)
        needs_review = (gap < GAP_THRESH) or (not sel_exact and any_exact)
        recs.append({
            "sample_id": r["sample_id"], "region_type": r.get("region_type", ""),
            "condition": r.get("condition", ""), "true_sn": true,
            "angles": ang_data,
            "selection_rule": "argmax(avg OCR score; score!=correct-probability)",
            "selected_angle": sel, "score_gap": round(gap, 4),
            "selected_exact": sel_exact,
            "any_angle_exact_diag": any_exact, "true_exact_angles": true_exact_angles,
            "needs_review": needs_review,
        })

    n = len(recs)
    per_angle = {str(a): sum(1 for r in recs if r["angles"][str(a)]["exact"]) for a in ANGLES}
    summary = {
        "note": "四方向候选/分数/选中/规则已存；任一方向命中=诊断上限，非系统准确率；"
                "selected 按规则独立于真值；分数非正确概率。",
        "n": n,
        "selection_rule": "argmax(avg OCR score)",
        "gap_threshold": GAP_THRESH,
        "per_angle_exact_diagnostic": per_angle,
        "any_angle_exact_diagnostic_upper_bound": sum(1 for r in recs if r["any_angle_exact_diag"]),
        "selected_exact_system": sum(1 for r in recs if r["selected_exact"]),
        "selected_matches_true_best": sum(
            1 for r in recs if str(r["selected_angle"]) in r["true_exact_angles"]),
        "needs_review_count": sum(1 for r in recs if r["needs_review"]),
    }
    (OUT / "dir_record.json").write_text(
        json.dumps({"summary": summary, "records": recs}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with open(OUT / "summary.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_id", "region_type", "selected_angle", "selected_exact",
                    "any_angle_exact_diag", "score_gap", "needs_review"])
        for r in recs:
            w.writerow([r["sample_id"], r["region_type"], r["selected_angle"],
                        r["selected_exact"], r["any_angle_exact_diag"],
                        r["score_gap"], r["needs_review"]])
    print("方向记录:", OUT)
    print("每方向命中(诊断):", per_angle)
    print(f"任一方向命中(诊断上限): {summary['any_angle_exact_diagnostic_upper_bound']}/{n}")
    print(f"规则选中方向命中(系统): {summary['selected_exact_system']}/{n}")
    print(f"选中=真值最优方向: {summary['selected_matches_true_best']}/{n}")
    print(f"需复核(冲突/证据不足): {summary['needs_review_count']}/{n}")


if __name__ == "__main__":
    main()