"""产品链路冒烟：建任务 → 上传真实照片 → 识别 → 核验 → 报告。

用真实推理（本地 mobile 或 server 模型），不伪造识别结果。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("REFLEXID_DATABASE_URL", "sqlite:///./data/smoke.db")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from backend.product.app import app  # noqa: E402

RAW = Path("dataset/raw")
PHOTOS = {
    "package_sn": RAW / "device1_dual_11.jpg",
    "body_sn": RAW / "device1_dual_11.jpg",
}


def main() -> int:
    with TestClient(app) as client:
        print("health:", client.get("/api/health").json())

        templates = client.get("/api/templates").json()["templates"]
        print("templates:", [t["key"] for t in templates])

        task = client.post("/api/tasks", json={"template_key": "laptop_fz_2026", "device_model": "ThinkPad E14"}).json()
        task_id = task["task_id"]
        print("task:", task_id)

        for item_key, path in PHOTOS.items():
            assert path.exists(), f"missing {path}"
            with path.open("rb") as handle:
                response = client.post(
                    f"/api/tasks/{task_id}/captures",
                    data={"item_key": item_key, "mode": "single"},
                    files={"file": (path.name, handle, "image/jpeg")},
                )
            print(item_key, response.status_code)
            data = response.json()
            print("  ->", data["result"]["predicted_sn"], data["result"]["status"], data["result"]["elapsed_ms"], "ms")

        detail = client.get(f"/api/tasks/{task_id}").json()
        print("progress:", detail["progress"])

        decision = client.post(f"/api/tasks/{task_id}/decide", json={}).json()
        print("decision:", decision["status"], decision["headline"])
        for check in decision["checks"]:
            print(f"  [{check['status']}] {check['label']}: {check['detail']}")

        report = client.get(f"/api/tasks/{task_id}/report").json()
        print("report captures:", len(report["captures"]))
        print("disclaimer:", report["disclaimer"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
