"""用 httpx 直连验证 /api/work 的 device_id 与 device2 待标注计数（避免 PowerShell 管道编码问题）。"""
import sys
from collections import Counter

import httpx

d = httpx.Client(trust_env=False, timeout=30).get("http://127.0.0.1:8010/api/work").json()
print("photos:", len(d["photos"]))
print("per-device:", dict(Counter(p.get("device_id", "?") for p in d["photos"])))
d2 = [p for p in d["photos"] if p.get("device_id") == "device2"]
print("device2 photos:", len(d2),
      "| device2 pending:", sum(1 for p in d2 if p["status"] == "pending"))
print("sample device_id:", d["photos"][0].get("device_id"))