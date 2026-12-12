"""端到端验证 /api/demo-recognize（对 device1_dual_11_prt 已框选区域）。"""
import csv
import json
import os
import sys

sys.path.insert(0, os.getcwd())

import httpx

row = next(r for r in csv.DictReader(
    open("dataset/eval_device1/manifest_frozen.csv", encoding="utf-8"))
    if r["sample_id"] == "device1_dual_11_prt")
c = httpx.Client(trust_env=False, timeout=600)
resp = c.post("http://127.0.0.1:8010/api/demo-recognize", json={
    "filename": row["filename"],
    "regions": [{
        "sample_id": row["sample_id"],
        "x": int(row["x"]), "y": int(row["y"]),
        "width": int(row["width"]), "height": int(row["height"]),
    }],
})
print("HTTP", resp.status_code)
print(json.dumps(resp.json(), ensure_ascii=False, indent=1)[:900])