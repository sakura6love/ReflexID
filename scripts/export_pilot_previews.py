"""导出 pilot 区域的原图带框预览与裁剪图，供人工核实位置/方向/目标 SN。"""
import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())

import cv2

from backend.quality import load_image

PILOT = "dataset/annotations_v2_pilot.csv"
RAW = Path("dataset/raw")
OUT = Path("dataset/pilot_review")


def _save(im, p: Path):
    ok, buf = cv2.imencode(".png", im)
    if ok:
        buf.tofile(str(p))


def main():
    rows = list(csv.DictReader(open(PILOT, encoding="utf-8")))
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for r in rows:
        fn = r["filename"]
        sid = r["sample_id"]
        img = load_image(RAW / fn)  # EXIF 校正后原图（与送 OCR 同一读图逻辑）
        x, y = int(r["x"]), int(r["y"])
        w, h = int(r["width"]), int(r["height"])
        full = img.copy()
        cv2.rectangle(full, (x, y), (x + w, y + h), (0, 0, 255), max(3, min(img.shape[:2]) // 400))
        cv2.putText(full, f"{sid}", (max(5, x), max(40, y - 12)),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 255), 4)
        crop = img[y : y + h, x : x + w]
        full_p = OUT / f"{sid}_full.png"
        crop_p = OUT / f"{sid}_crop.png"
        _save(full, full_p)
        _save(crop, crop_p)
        manifest.append({
            "sample_id": sid, "file": fn, "region_type": r["region_type"],
            "true_sn": r["true_sn"], "box": [x, y, w, h],
            "image_size": [img.shape[1], img.shape[0]],
            "full": str(full_p), "crop": str(crop_p),
        })
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"导出 {len(manifest)} 个区域 -> {OUT}")
    for m in manifest:
        print(f'  {m["sample_id"]:24s} {m["region_type"]:9s} box={m["box"]} '
              f'img={m["image_size"]} true_sn={m["true_sn"]}')


if __name__ == "__main__":
    main()
