"""真实后端端到端接口验证（真实推理，不模拟）。

验证:
    - GET /health 存活
    - GET /ready 初始未就绪
    - POST /api/recognize-region 真实图片识别（触发模型加载）
    - GET /ready 加载后就绪
    - 空图片识别（无文字）-> empty
"""

import time

import cv2
import httpx
import numpy as np

BASE = "http://127.0.0.1:8000"
CLIENT = httpx.Client(trust_env=False, timeout=httpx.Timeout(600.0))


def make_image(text: str, path: str, clear: bool = True):
    img = np.ones((140, 500, 3), dtype=np.uint8) * 255
    if text:
        color = (0, 0, 0) if clear else (200, 200, 200)
        cv2.putText(img, text, (20, 95), cv2.FONT_HERSHEY_SIMPLEX, 2.2, color, 4)
    ok, buf = cv2.imencode(".png", img)
    buf.tofile(path)


def main():
    # 等待服务启动
    for i in range(30):
        try:
            r = CLIENT.get(f"{BASE}/health")
            print(f"[health] 状态码={r.status_code} 响应={r.text}")
            break
        except Exception as e:
            if i == 29:
                print(f"[health] 服务未能启动: {type(e).__name__}: {e}")
                return
            time.sleep(1)

    # /ready 初始（模型未加载）
    r = CLIENT.get(f"{BASE}/ready")
    print(f"[ready 初始] 状态码={r.status_code} 响应={r.text}")

    # 真实识别（触发模型加载）
    make_image("ABC123", "tmp_abc123.png")
    with open("tmp_abc123.png", "rb") as f:
        files = {"file": ("abc123.png", f, "image/png")}
        data = {"region_type": "printed", "x": "0", "y": "0", "width": "0", "height": "0"}
        t0 = time.time()
        r = CLIENT.post(f"{BASE}/api/recognize-region", files=files, data=data)
        elapsed = time.time() - t0
    print(f"[recognize 真实图片] 状态码={r.status_code} 耗时={elapsed:.1f}s")
    print(f"  响应={r.text}")
    leaked = ("reflexid_" in r.text) or (":\\" in r.text) or ("/tmp" in r.text)
    print(f"  含临时路径泄露={leaked}")

    # /ready 加载后
    r = CLIENT.get(f"{BASE}/ready")
    print(f"[ready 加载后] 状态码={r.status_code} 响应={r.text}")

    # 空图片识别
    make_image("", "tmp_empty.png")
    with open("tmp_empty.png", "rb") as f:
        files = {"file": ("empty.png", f, "image/png")}
        data = {"region_type": "printed", "x": "0", "y": "0", "width": "0", "height": "0"}
        r = CLIENT.post(f"{BASE}/api/recognize-region", files=files, data=data)
    print(f"[recognize 空图片] 状态码={r.status_code}")
    print(f"  响应={r.text}")


if __name__ == "__main__":
    main()
