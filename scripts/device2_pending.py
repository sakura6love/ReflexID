"""生成 device2 待标注照片列表（不预测 device3，不重跑）。"""
import csv
from pathlib import Path

WORK = "dataset/annotation_work.csv"
OUT = "dataset/device2_pending.csv"


def main():
    rows = list(csv.DictReader(open(WORK, encoding="utf-8")))
    photos: dict[str, list[dict]] = {}
    for r in rows:
        photos.setdefault(r["filename"], []).append(r)
    pending = []
    for fn, rs in photos.items():
        if rs[0]["device_id"] != "device2":
            continue
        ready = all(x["region_status"] == "confirmed"
                    and x["true_sn_status"] in ("confirmed", "unreadable") for x in rs)
        if not ready:
            pending.append({
                "filename": fn, "device_id": "device2",
                "regions": len(rs),
                "confirmed_within": sum(1 for x in rs if x["region_status"] == "confirmed"),
            })
    pending.sort(key=lambda x: x["filename"])
    Path(OUT).parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["filename", "device_id", "regions", "confirmed_within"])
        w.writeheader()
        w.writerows(pending)
    print(f"device2 待标注照片: {len(pending)} / 共 {sum(1 for rs in photos.values() if rs[0]['device_id']=='device2')}")
    print(f"清单: {OUT}")
    for p in pending[:60]:
        print(f"  {p['filename']}  regions={p['regions']} confirmed={p['confirmed_within']}")


if __name__ == "__main__":
    main()