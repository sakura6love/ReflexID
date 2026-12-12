"""生成全部已标注区域的缩略图核查页（HTML），重点核查方向/类型/条码干扰。

读取 work 草稿中所有 region_status==confirmed 的区域（含看不清），生成：
    - 原图缩略（带框）
    - 裁剪图 0°/90°/180° 缩略（观察文字朝向）
    - HTML 表格：sample_id / region_type(待人工复核身份与标记形式) / condition / 三个方向
供人工核查对象身份(机身/包装)、标记形式(雕刻/印刷标签/未知)、方向、条码干扰。
"""
import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())

import cv2

from backend.quality import load_image

WORK = "dataset/annotation_work.csv"
RAW = Path("dataset/raw")
OUT = Path("dataset/eval_device1/thumbnails")
MAXW = 360


def _save(im, p: Path):
    h, w = im.shape[:2]
    if w > MAXW:
        im = cv2.resize(im, (MAXW, int(h * MAXW / w)))
    ok, buf = cv2.imencode(".png", im)
    if ok:
        buf.tofile(str(p))


def _rot(im, a):
    if a == 0:
        return im
    if a == 90:
        return cv2.rotate(im, cv2.ROTATE_90_CLOCKWISE)
    if a == 180:
        return cv2.rotate(im, cv2.ROTATE_180)
    return cv2.rotate(im, cv2.ROTATE_90_COUNTERCLOCKWISE)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = [r for r in csv.DictReader(open(WORK, encoding="utf-8"))
            if r["region_status"] == "confirmed"]
    cards = []
    for r in rows:
        sid = r["sample_id"]
        img = load_image(RAW / r["filename"])
        x, y, w, h = int(r["x"]), int(r["y"]), int(r["width"]), int(r["height"])
        full = img.copy()
        cv2.rectangle(full, (x, y), (x + w, y + h), (0, 0, 255), max(4, min(img.shape[:2]) // 400))
        roi = img[y : y + h, x : x + w]
        _save(full, OUT / f"{sid}__full.png")
        imgs = {}
        for a in (0, 90, 180):
            _save(_rot(roi, a), OUT / f"{sid}__{a}.png")
            imgs[a] = f"thumbnails/{sid}__{a}.png"
        cards.append({
            "sid": sid, "rtype": r["region_type"], "cond": r["condition"],
            "status": r["true_sn_status"], "src": r["source_photo_type"],
            "full": f"thumbnails/{sid}__full.png", "imgs": imgs,
        })

    html = ["""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"/>
<title>已标注区域缩略图核查</title>
<style>body{font-family:system-ui,"Microsoft YaHei";background:#11151c;color:#dde3ea;margin:12px}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #2a3342;padding:6px;vertical-align:top;font-size:12px}
th{background:#1b2230;position:sticky;top:0}img{max-width:220px;border:1px solid #33404f;margin:2px}
.tag{padding:1px 6px;border-radius:8px;background:#2a3342;font-size:11px}</style></head><body>
<h3>已标注区域缩略图核查（对象身份/标记形式/方向/条码）</h3>
<p>说明：region_type 仅为标注类型，<b>对象身份(机身/包装)与标记形式(雕刻/印刷/未知)需人工复核</b>；"看不清"包装真值待核实。</p>
<table><tr><th>sample_id</th><th>标注类型/来源</th><th>condition</th><th>真值状态</th><th>原图(带框)</th><th>0°</th><th>90°</th><th>180°</th></tr>"""]
    for c in cards:
        html.append(
            f"<tr><td>{c['sid']}</td>"
            f"<td><span class='tag'>{c['rtype']}</span><br>{c['src']}</td>"
            f"<td>{c['cond']}</td><td>{c['status']}</td>"
            f"<td><img src='{c['full']}'/></td>"
            f"<td><img src='{c['imgs'][0]}'/></td>"
            f"<td><img src='{c['imgs'][90]}'/></td>"
            f"<td><img src='{c['imgs'][180]}'/></td></tr>"
        )
    html.append("</table></body></html>")
    (OUT.parent / "thumbnails.html").write_text("\n".join(html), encoding="utf-8")
    print(f"缩略图核查页: {OUT.parent / 'thumbnails.html'}  (共 {len(cards)} 个已标注区域)")


if __name__ == "__main__":
    main()
