"""OCR 引擎冒烟测试：加载模型、预测合成图片、验证结果解析和序列化。

合成文字图可用于接口冒烟测试，但不能据此报告真实准确率。
"""

import json
import os
import sys
import time

import cv2
import numpy as np

sys.path.insert(0, ".")


def main():
    # 生成合成文字图
    img = np.ones((100, 400, 3), dtype=np.uint8) * 255
    cv2.putText(img, "ABC123", (50, 70), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 0, 0), 3)
    ok, buf = cv2.imencode(".png", img)
    buf.tofile("_smoke.png")

    from backend.ocr_engine import OCREngine

    engine = OCREngine()
    print("Loading model (may download on first run)...")
    t0 = time.perf_counter()
    engine.load()
    print(f"Model loaded in {time.perf_counter() - t0:.1f}s")

    result = engine.predict("_smoke.png")
    print(f"Status: {result.status}")
    print(f"Detections: {len(result.detections)}")
    for d in result.detections:
        print(f"  text={d.text!r} score={d.score:.4f} quad_len={len(d.quad)}")
    print(f"Raw texts: {result.raw_texts}")

    # 验证 JSON 序列化
    js = result.to_json()
    parsed = json.loads(js)
    print(f"JSON keys: {list(parsed.keys())}")

    # 验证 model_info
    print(f"Model info: {engine.model_info()}")

    os.remove("_smoke.png")
    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
