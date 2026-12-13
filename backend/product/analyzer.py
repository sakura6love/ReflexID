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

    # 合并同一 SN 的多行重复，保留分值最高的一次
    best: dict[str, dict] = {}
    for item in out:
        prev = best.get(item["sn"])
        if prev is None or (item["heuristic"], item["ocr_score"]) > (prev["heuristic"], prev["ocr_score"]):
            best[item["sn"]] = item
    return sorted(best.values(), key=lambda d: (d["heuristic"], d["ocr_score"]), reverse=True)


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
        # 同框要求两个不同 SN 位于画面不同位置
        distinct: list[dict] = []
        for cand in candidates:
            if all(c["sn"] != cand["sn"] and _far(c["bbox"], cand["bbox"]) for c in distinct):
                distinct.append(cand)
        if len(distinct) >= 2:
            facts["both_found"] = True
            facts["found"] = [
                {"sn": c["sn"], "bbox": c["bbox"], "ocr_score": c["ocr_score"], "char_h": c["char_h"]}
                for c in distinct[:2]
            ]
        else:
            facts["issues"].append("need_both")

    if facts["both_found"]:
        facts["message"] = "两处 SN 都在画面内，可以拍了"
    elif "too_small" in facts["issues"]:
        facts["message"] = "字符太小，向标签靠近一些"
    elif "off_center" in facts["issues"]:
        facts["message"] = "SN 偏离画面中心，按箭头方向移动手机"
    elif facts["angle"] in ("vertical", "rotated"):
        facts["message"] = "SN 是竖排/斜排，把手机转成同一方向再拍"
    else:
        facts["message"] = "SN 已进入画面，保持稳定"
    return facts


def _far(a: list[float], b: list[float]) -> bool:
    acx, acy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return abs(acx - bcx) > 0.2 or abs(acy - bcy) > 0.2
