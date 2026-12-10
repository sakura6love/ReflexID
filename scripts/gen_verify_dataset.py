"""生成用于评测流程验证的合成数据集（真实 OCR 推理，不使用模拟结果）。

注意：这是合成图，仅用于验证评测流程是否正确，不能据此报告真实准确率。

覆盖场景:
    v1 完全正确     : img_full.png  文本 ABC123, 真值 ABC123
    v2 部分匹配     : img_partial.png 文本 ABC123, 真值 ABC1234（识别少于真值 -> 非完全匹配）
    v3 空识别       : img_empty.png 无文字, 真值 ABC999
    v4 缺失图片     : img_missing.jpg 不存在, 真值 ABC777
    v5/v6 两码不一致: p5 包装 img_pkg.png(ABC123,printed) + 机身 img_body.png(XYZ789,engraved)
"""

import csv
import os
import tempfile
from pathlib import Path

import cv2
import numpy as np

OUT = Path(tempfile.gettempdir()) / "reflexid_verify"

ANNOTATION_FIELDS = [
    "sample_id", "device_id", "session_id", "pair_id", "frame_id",
    "filename", "region_type", "true_sn", "condition", "split",
    "x", "y", "width", "height", "task_type",
]


def make_image(text: str, path: Path):
    img = np.ones((140, 520, 3), dtype=np.uint8) * 255
    if text:
        cv2.putText(img, text, (20, 95), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (0, 0, 0), 4)
    ok, buf = cv2.imencode(".png", img)
    buf.tofile(str(path))


def row(**kw):
    base = {k: "" for k in ANNOTATION_FIELDS}
    base.update(kw)
    return base


def main():
    OUT.mkdir(parents=True, exist_ok=True)

    make_image("ABC123", OUT / "img_full.png")
    make_image("ABC123", OUT / "img_partial.png")
    make_image("", OUT / "img_empty.png")
    make_image("ABC123", OUT / "img_pkg.png")
    make_image("XYZ789", OUT / "img_body.png")
    # img_missing.jpg 故意不生成

    rows = [
        row(sample_id="v1", device_id="d1", session_id="s1", pair_id="p1",
            frame_id="f1", filename="img_full.png", region_type="printed",
            true_sn="ABC123", condition="normal", split="test"),
        row(sample_id="v2", device_id="d2", session_id="s2", pair_id="p2",
            frame_id="f2", filename="img_partial.png", region_type="printed",
            true_sn="ABC1234", condition="normal", split="test"),
        row(sample_id="v3", device_id="d3", session_id="s3", pair_id="p3",
            frame_id="f3", filename="img_empty.png", region_type="printed",
            true_sn="ABC999", condition="normal", split="test"),
        row(sample_id="v4", device_id="d4", session_id="s4", pair_id="p4",
            frame_id="f4", filename="img_missing.jpg", region_type="printed",
            true_sn="ABC777", condition="normal", split="test"),
        row(sample_id="v5", device_id="d5", session_id="s5", pair_id="p5",
            frame_id="f5", filename="img_pkg.png", region_type="printed",
            true_sn="ABC123", condition="normal", split="test", task_type="dual"),
        row(sample_id="v6", device_id="d5", session_id="s5", pair_id="p5",
            frame_id="f6", filename="img_body.png", region_type="engraved",
            true_sn="XYZ789", condition="normal", split="test", task_type="dual"),
    ]

    ann = OUT / "annotations.csv"
    with open(ann, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ANNOTATION_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"数据集目录: {OUT}")
    print(f"标注文件: {ann}")


if __name__ == "__main__":
    main()
