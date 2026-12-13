"""云端 mobile 模型对照实验（走真实产品接口 captures，而非实时快扫）。

为什么要走 captures：/api/scan/frame 是实时引导用的 720px 快扫，精度不是它的目标；
正式识别走 /api/tasks/{id}/captures，会做 1000px 缩放 + 四方向搜索。
本脚本用冻结清单的 21 个区域，把区域**在本地按原图坐标裁好**再上传，
与本地评测的输入完全一致，这样两套数字才可比。
"""

from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

import httpx
import urllib3

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.product import imaging  # noqa: E402

urllib3.disable_warnings()

BASE = "https://1.95.160.239"
ROOT = Path(r"D:\Desktop\ReflexID")
MANIFEST = ROOT / "dataset/eval_device1/manifest_frozen.csv"
TAG = __import__("os").environ.get("CLOUD_EVAL_TAG", "cloud_mobile")
OUT = ROOT / "dataset/eval_device1" / TAG


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def png_bytes(img) -> bytes:
    import cv2

    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError("encode failed")
    return buf.tobytes()


def main() -> int:
    rows = list(csv.DictReader(MANIFEST.open(encoding="utf-8-sig")))
    OUT.mkdir(parents=True, exist_ok=True)
    client = httpx.Client(base_url=BASE, verify=False, timeout=240.0)
    ready = client.get("/api/ready").json()
    print("ready:", ready)
    if not ready.get("model_loaded"):
        print("模型未就绪，终止")
        return 2

    created = client.post("/api/tasks", json={"template_key": "laptop_fz_2026", "device_model": "eval-cloud"}).json()
    task_id = created.get("task_id") or created.get("id")
    print("task:", task_id)

    out_rows = []
    total_edit = 0
    total_chars = 0
    exact = 0
    for row in rows:
        image = imaging.decode((ROOT / "dataset/raw" / row["filename"]).read_bytes())
        x, y, w, h = (int(row[k]) for k in ("x", "y", "width", "height"))
        crop = image[y : y + h, x : x + w]
        truth = row["true_sn"].strip()

        started = time.time()
        response = client.post(
            f"/api/tasks/{task_id}/captures",
            files={"file": (f"{row['sample_id']}.png", png_bytes(crop), "image/png")},
            data={"item_key": "package_sn", "mode": "single"},
        )
        wall = int((time.time() - started) * 1000)
        payload = response.json()
        result = payload.get("result") or {}
        candidates = result.get("candidates") or []
        best = (candidates[0] or {}).get("sn", "") if candidates else ""
        orientation = result.get("orientation")
        raw_text = result.get("raw_text", "")

        pred = best or ""
        ed = edit_distance(truth, pred) if pred else len(truth)
        is_exact = bool(pred) and pred == truth
        exact += 1 if is_exact else 0
        total_edit += ed
        total_chars += len(truth)

        out_rows.append(
            {
                "sample_id": row["sample_id"],
                "filename": row["filename"],
                "truth": truth,
                "pred": pred,
                "orientation": orientation,
                "raw_text": raw_text,
                "candidates": ";".join(f"{(c or {}).get('sn','')}:{(c or {}).get('score',0)}" for c in candidates),
                "edit": ed,
                "exact": is_exact,
                "wall_ms": wall,
                "server_ms": result.get("elapsed_ms"),
                "status": result.get("status"),
            }
        )
        print(f"{row['sample_id']:<26} truth={truth:<10} pred={pred:<12} angle={orientation} wall={wall}ms")

    with (OUT / f"{TAG}.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys()))
        writer.writeheader()
        writer.writerows(out_rows)

    summary = {
        "engine": ready.get("models"),
        "n": len(out_rows),
        "exact": exact,
        "exact_rate": round(exact / len(out_rows), 4),
        "cer": round(total_edit / max(total_chars, 1), 4),
        "edit_total": total_edit,
        "chars_total": total_chars,
        "wall_ms_avg": round(sum(r["wall_ms"] for r in out_rows) / len(out_rows), 1),
        "max_side_env": __import__("os").environ.get("REFLEXID_OCR_MAX_SIDE", ""),
        "note": f"云端 ECS / tag={TAG} / 四方向搜索 / 只有字面像 SN 的候选才停止搜索；"
                "输入为本地按原图坐标裁好的区域",
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
