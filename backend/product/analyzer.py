"""SN 候选提取与画面解读。

这里只做「看起来像不像 SN」的启发式排序，明确不是正确概率；
最终判定交给 decide 阶段的规则与拒识策略。
"""

from __future__ import annotations

import re

from .imaging import box_angle, quad_to_bbox
from ..sn_parse import strip_label_prefix

# 明显不是 SN 的标签词
_STOPWORDS = {
    "SERIAL", "SERIALNO", "SERIALNUMBER", "MODEL", "IMEI", "MEID", "SN", "NO", "NUMBER",
    "MADE", "CHINA", "INPUT", "OUTPUT", "RATED", "VOLTAGE", "POWER", "WARNING", "MOTOROLA",
    "LENOVO", "HUAWEI", "XIAOMI", "APPLE", "SAMSUNG", "TYPE", "REF", "P/N", "S/N",
}

_TOKEN_RE = re.compile(r"^[A-Z0-9][A-Z0-9\-]{5,23}$")

# 明显属于「别的编号」的东西：MAC/WLAN/WiFi/蓝牙地址、超长哈希、纯日期
_NOT_SN_RE = re.compile(
    r"(?i)(?:^|[^A-Z0-9])(?:MAC|WLAN|WIFI|WI-FI|BT|BTADDR|IP)[\s:=]*[0-9A-F]{8,}"
)
_LONG_HEX_RE = re.compile(r"^[0-9A-F]{12,}$")
# 「W + 12~14 位十六进制」这类是 WiFi/蓝牙 MAC 的典型写法，机身和包装标签上都有，
# 但它不是设备序列号，必须明显降权，否则会盖过真正的 SN。
_HEX_TAIL_RE = re.compile(r"[0-9A-F]{10,}$")


def _compact(text: str) -> str:
    return re.sub(r"[\s:：]+", "", text).upper()


def sn_like(text: str) -> tuple[str, float] | None:
    """返回 (规范化 SN, 启发式分值 0..1)；不像 SN 返回 None。"""
    stripped, _ = strip_label_prefix(text)
    compact = _compact(stripped)
    if not compact or compact in _STOPWORDS:
        return None
    if not _TOKEN_RE.match(compact):
        return None
    if compact.replace("-", "") in _STOPWORDS:
        return None

    letters = sum(ch.isalpha() for ch in compact)
    digits = sum(ch.isdigit() for ch in compact)
    if letters == 0 and digits < 8:
        return None
    if letters + digits < 6:
        return None

    score = 0.45
    if letters and digits:
        score += 0.25
    if 8 <= len(compact) <= 16:
        score += 0.15
    if letters >= 3:
        score += 0.05
    if "-" in compact:
        score -= 0.2
    if letters == 0:
        score -= 0.15
    # 机身上的 MAC/WLAN 地址、长十六进制串很容易被读成"像 SN"，
    # 但业务上不能拿来当设备序列号：明显降权，避免它盖过真 SN。
    if _NOT_SN_RE.search(text):
        score -= 0.55
    if _LONG_HEX_RE.match(compact):
        score -= 0.35
    if len(compact) >= 13 and _HEX_TAIL_RE.search(compact):
        score -= 0.45
    if len(compact) > 16:
        score -= 0.2
    return compact, round(min(max(score, 0.0), 0.99), 3)


def plausible_sn(sn: str) -> bool:
    """字面是否像一个真 SN —— 只用来决定「还要不要换方向再试一次」。

    和 heuristic 分不同：这里不判断它是不是机身码，只排除明显的乱码。
    动机：方向搜索原先用「有没有候选」当停止条件，但 server 模型在侧转标签上
    也会吐出 `AALARREN` 这类乱码候选，导致永远停在 0°，把方向问题伪装成识别失败。
    """
    if not (6 <= len(sn) <= 24):
        return False
    if not any(ch.isdigit() for ch in sn):
        return False
    if len(set(sn)) < 4:
        return False
    if sn.count("-") > 2:
        return False
    # 连续 4 个相同字符几乎只出现在误识别里（如 ARLARRRR）
    for index in range(len(sn) - 3):
        if len(set(sn[index : index + 4])) == 1:
            return False
    return True


def candidates_from_detections(detections: list[dict], width: int, height: int) -> list[dict]:
    """把 OCR 检测结果转成候选列表（含归一化包围盒）。"""
    out: list[dict] = []
    for det in detections:
        hit = sn_like(det.get("text", ""))
        if not hit:
            continue
        sn, heuristic = hit
        quad = det.get("quad") or []
        if not quad:
            continue
        x0, y0, x1, y1 = quad_to_bbox(quad)
        out.append(
            {
                "raw": det.get("text", ""),
                "sn": sn,
                "ocr_score": round(float(det.get("score", 0.0)), 4),
                "heuristic": heuristic,
                "bbox": [
                    round(x0 / max(width, 1), 4),
                    round(y0 / max(height, 1), 4),
                    round(x1 / max(width, 1), 4),
                    round(y1 / max(height, 1), 4),
                ],
                "char_h": round((y1 - y0) / max(height, 1), 4),
                "angle": box_angle(quad),
            }
        )

    # 仅合并「同一 SN 且空间重叠」的重复；保留相同 SN 在不同物理位置的检测结果。
    ranked = sorted(out, key=lambda d: (d["heuristic"], d["ocr_score"]), reverse=True)
    kept: list[dict] = []
    for item in ranked:
        dup = any(k["sn"] == item["sn"] and _near(k["bbox"], item["bbox"]) for k in kept)
        if not dup:
            kept.append(item)
    return kept


def _angle_bucket(angle: float) -> str:
    a = abs(angle)
    if a <= 12:
        return "horizontal"
    if a >= 70:
        return "vertical"
    return "rotated"


def interpret(
    candidates: list[dict],
    detections: list[dict],
    mode: str,
    width: int,
    height: int,
) -> dict:
    """把候选与检测结果转成给前端引导用的结构化事实。"""
    facts: dict = {
        "text_count": len(detections),
        "candidate_count": len(candidates),
        "found": [],
        "both_found": False,
        "best": None,
        "angle": "none",
        "coverage": 0.0,
        "focus": None,
        "issues": [],
        "message": "",
    }

    if not detections:
        facts["issues"].append("no_text")
        facts["message"] = "画面里没有可读文字，先对准标签"
        return facts

    if not candidates:
        facts["issues"].append("no_sn")
        facts["message"] = "读到文字但不像 SN，靠近一点只框住那行字"
        return facts

    facts["found"] = [
        {"sn": c["sn"], "bbox": c["bbox"], "ocr_score": c["ocr_score"], "char_h": c["char_h"]}
        for c in candidates[:4]
    ]

    primary = candidates[0]
    facts["best"] = primary
    facts["angle"] = _angle_bucket(primary["angle"])
    facts["coverage"] = primary["char_h"]
    facts["focus"] = primary["bbox"]

    x0, y0, x1, y1 = primary["bbox"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if abs(cx - 0.5) > 0.24 or abs(cy - 0.5) > 0.24:
        facts["issues"].append("off_center")
    if primary["char_h"] < 0.026:
        facts["issues"].append("too_small")

    if mode == "coframe":
        # 同框：只判断「候选是否分布在两处不同物理位置」，不要求两个不同字符串，
        # 也不在此推断对象身份（包装/机身）——那需要人工确认。
        regions = _spread_regions(candidates)
        facts["coframe_candidates"] = {
            "present": len(regions) >= 2,
            "count": len(regions),
            "regions": regions[:3],
        }
        facts["both_found"] = len(regions) >= 2  # 仅“候选位置存在”，不代表双码已确认
        if len(regions) >= 2:
            facts["found"] = [
                {"sn": r["sn"], "bbox": r["bbox"], "ocr_score": r["ocr_score"], "char_h": r["char_h"]}
                for r in regions[:2]
            ]
        else:
            facts["issues"].append("need_both")

    if facts["both_found"]:
        facts["message"] = "检测到两处候选，请在确认页人工核对对象身份"
    elif "need_both" in facts["issues"]:
        facts["message"] = "只检测到一处候选，请后退让包装与机身同时入镜"
    elif "too_small" in facts["issues"]:
        facts["message"] = "字符太小，向标签靠近一些"
    elif "off_center" in facts["issues"]:
        facts["message"] = "SN 偏离画面中心，按箭头方向移动手机"
    elif facts["angle"] in ("vertical", "rotated"):
        facts["message"] = "SN 是竖排/斜排，把手机转成同一方向再拍"
    else:
        facts["message"] = "SN 已进入画面，保持稳定"
    return facts


def _near(a: list[float], b: list[float], thr: float = 0.08) -> bool:
    """两个归一化包围盒中心几乎重合（同一处文字的重复检测）。"""
    acx, acy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return abs(acx - bcx) < thr and abs(acy - bcy) < thr


def _spread_regions(candidates: list[dict], thr: float = 0.15) -> list[dict]:
    """按物理位置把候选聚类，返回每处代表（分最高者）。

    同一标签上的多个编号位置接近，会落入同一簇 —— 因此不会被当成「两处」。
    返回的是候选 dict（含 sn / bbox / ocr_score / char_h），不含对象身份。
    """
    clusters: list[dict] = []
    for cand in sorted(candidates, key=lambda d: (d["heuristic"], d["ocr_score"]), reverse=True):
        cx = (cand["bbox"][0] + cand["bbox"][2]) / 2
        cy = (cand["bbox"][1] + cand["bbox"][3]) / 2
        placed = False
        for cl in clusters:
            if abs(cl["cx"] - cx) < thr and abs(cl["cy"] - cy) < thr:
                placed = True
                break
        if not placed:
            clusters.append({"cx": cx, "cy": cy, "rep": cand})
    return [dict(cl["rep"]) for cl in clusters]
