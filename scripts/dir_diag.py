"""方向诊断：对每个已标注区域分别用 0/90/180/270 旋转预测，判断侧转能否恢复标签识别。

重要:
    - 这是**诊断实验**，不按真值挑选最佳方向当作系统结果。
    - 保存每方向的原始裁剪图、raw_text、解析后 SN、编辑距离。
    - 模型方向分类范围核实：PP-OCRv5 的 use_textline_orientation 仅处理 0°/180°(倒置)，
      90°/270° 侧转需图像旋转预处理，不能假定开启分类即解决所有 90° 场景。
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
OUT = Path("dataset/eval_device1/dir_diag")
ANGLES = (0, 90, 180, 270)


def _extract(ocr):
    if ocr.status == "error":
        return "", "error", ""
    texts = [d.text.strip() for d in ocr.detections if d.text.strip()]
    unique = list(dict.fromkeys(texts))
    if not unique:
        return "", "empty", ""
    if len(unique) > 1:
        return "", "ambiguous", " | ".join(unique)
    stripped, _ = strip_label_prefix(unique[0])
    return stripped, "ok", unique[0]


def _rot(img, angle):
    if angle == 0:
        return img
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)


def main():
    rows = list(csv.DictReader(open(MANIFEST, encoding="utf-8")))
    OUT.mkdir(parents=True, exist_ok=True)
    from backend.ocr_engine import get_engine

    eng = get_engine()
    eng.load()

    per_sample = []
    for r in rows:
        img = load_image(RAW / r["filename"])
        x, y = int(r["x"]), int(r["y"])
        w, h = int(r["width"]), int(r["height"])
        roi = img[y : y + h, x : x + w]
        true = (r["true_sn"] or "").strip()
        rec = {"sample_id": r["sample_id"], "region_type": r["region_type"],
               "source_photo_type": r.get("source_photo_type", ""),
               "hard_sample": r.get("hard_sample", ""), "true_sn": true, "angles": {}}
        for ang in ANGLES:
            rim = _rot(roi, ang)
            p = OUT / f"{r['sample_id']}__{ang:03d}.png"
            ok, buf = cv2.imencode(".png", rim)
            if ok:
                buf.tofile(str(p))
            t0 = time.perf_counter()
            ocr = eng.predict(rim)
            elapsed = int((time.perf_counter() - t0) * 1000)
            pred, status, raw = _extract(ocr)
            exact = bool(pred) and evaluate_sn(true, pred)["is_exact"]
            ed = char_error_rate(true, pred)["edit_distance"] if pred else len(true)
            rec["angles"][str(ang)] = {
                "predicted": pred, "raw_text": raw, "status": status,
                "exact": exact, "edit_distance": ed, "elapsed_ms": elapsed,
                "rotated_image": str(p),
            }
        per_sample.append(rec)

    per_angle = {}
    for ang in ANGLES:
        ex = sum(1 for r in per_sample if r["angles"][str(ang)]["exact"])
        n = len(per_sample)
        per_angle[str(ang)] = {"exact": ex, "n": n, "accuracy": ex / n if n else 0.0}

    recovered = [r["sample_id"] for r in per_sample
                 if any(a["exact"] for a in r["angles"].values())]

    out = {
        "note": "方向诊断实验；不按真值挑选最佳方向作为系统结果；"
                "use_textline_orientation 仅覆盖 0/180，90/270 需输入侧转。",
        "per_angle_summary": per_angle,
        "recovered_by_some_rotation_count": len(recovered),
        "recovered_sample_ids": recovered,
        "per_sample": per_sample,
    }
    (OUT / "dir_diag.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("每方向整串正确(诊断):")
    for ang in ANGLES:
        s = per_angle[str(ang)]
        print(f"  {ang:3d}°: {s['exact']}/{s['n']} ({s['accuracy']:.1%})")
    print(f"被任一旋转恢复整串正确的样本: {len(recovered)}/{len(per_sample)}")
    print("目录:", OUT)


if __name__ == "__main__":
    main()
