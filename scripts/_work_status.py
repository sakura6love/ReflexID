"""临时：查看标注工作进度。"""
import csv

rows = list(csv.DictReader(open("dataset/annotation_work.csv", encoding="utf-8")))
photos: dict[str, list[dict]] = {}
for r in rows:
    photos.setdefault(r["filename"], []).append(r)


def ready(r):
    return r["region_status"] == "confirmed" and r["true_sn_status"] in ("confirmed", "unreadable")


conf = [r for r in rows if ready(r)]
done = [fn for fn, rs in photos.items() if all(ready(x) for x in rs)]
print("total_regions", len(rows))
print("confirmed_regions", len(conf))
print("photos_fully_confirmed", len(done))
print("---- confirmed regions ----")
for r in conf:
    print(
        r["sample_id"], "|", r["filename"], "|", r["region_type"], "|",
        r["true_sn_status"], "|", repr(r["true_sn"]), "|",
        f"box=({r['x']},{r['y']},{r['width']},{r['height']})", "|",
        "task=" + r["task_type"],
    )
