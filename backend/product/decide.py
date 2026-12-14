"""核验决策：把采集结果翻译成「可提交 / 需补拍 / 不一致」与失败归因。

原则：
- 只有两侧都独立识别成功且一致，才可能判 pass；缺少一侧一律 review。
- 明确不一致是硬失败（source_mismatch），因为这会带来退单/骗补风险。
- 归因只给五类，且「官方口径不符」类只提示人工核对，不猜规则。
"""

from __future__ import annotations

from . import db
from .analyzer import plausible_sn

ATTRIBUTIONS = {
    "capture_quality": "照片质量不足（反光 / 模糊 / 太暗）",
    "missing_content": "缺少必需材料或画面未拍全",
    "source_mismatch": "两处标识不一致",
    "upstream_data": "上游资料疑似有误，需人工核对",
    "undetermined": "原因待定，需人工复核",
}


def _quality_level(capture: dict) -> str:
    q = capture.get("quality") or {}
    return (q.get("verdict") or {}).get("level", "ok")


def _captures_by_item(captures: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for cap in captures:
        out[cap["item_key"]] = [cap]
    return out


def _results_by_capture(results: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for res in results:
        out[res["capture_id"]] = res
    return out


def decide(task: dict, items: list[dict], captures: list[dict], results: list[dict],
           reviews: dict[str, dict] | None = None) -> dict:
    by_item = _captures_by_item(captures)
    by_capture = _results_by_capture(results)
    manual = reviews or {}
    checks: list[dict] = []
    reasons: list[dict] = []

    def add(key: str, label: str, status: str, detail: str, attribution: str = "", action: str = "") -> None:
        checks.append(
            {
                "key": key,
                "label": label,
                "status": status,  # pass / warn / fail
                "detail": detail,
                "attribution": attribution,
                "next_action": action,
            }
        )

    def _quality_ok(cap: dict) -> bool:
        return ((cap.get("quality") or {}).get("verdict") or {}).get("level") != "bad"

    def _acceptable(cap: dict, res: dict | None) -> bool:
        """可作为「可接受预测」参与一致性比较：status ok + 非空 + 质量不差 + 字面像 SN（非乱码）；人工判废则不参与。"""
        if not res or not _quality_ok(cap):
            return False
        m = manual.get(cap["id"])
        if m and m.get("action") == "reject":
            return False
        if m and m.get("action") == "correct":
            return plausible_sn((m.get("corrected_sn") or "").strip())
        if res.get("status") != "ok":
            return False
        sn = (res.get("predicted_sn") or "").strip()
        if not sn or not _quality_ok(cap):
            return False
        return plausible_sn(sn)

    # 1) 必需项是否都有可用照片
    for item in items:
        if not item["required"]:
            continue
        caps = by_item.get(item["item_key"], [])
        if not caps:
            add(
                f"present:{item['item_key']}",
                item["label"],
                "fail",
                "还没有拍摄该项",
                "missing_content",
                f"补拍「{item['label']}」",
            )
            continue
        usable = [c for c in caps if _quality_level(c) != "bad"]
        if not usable:
            add(
                f"present:{item['item_key']}",
                item["label"],
                "warn",
                f"已拍 {len(caps)} 张，但影像质量不达标",
                "capture_quality",
                f"重拍「{item['label']}」：注意反光与对焦",
            )
        else:
            add(f"present:{item['item_key']}", item["label"], "pass", f"已拍 {len(caps)} 张，可用 {len(usable)} 张")

    # 2) 两侧 SN 独立识别后的一致性（只用「可接受预测」，乱码/低质量/空 不参与）
    sn_items = [i for i in items if i["kind"] == "sn"]

    # 同一原图不得被重复用作两侧证据（独立性）
    image_use: dict[str, set] = {}
    for item in sn_items:
        for cap in by_item.get(item["item_key"], []):
            path = (cap.get("quality") or {}).get("image_sha256") or cap.get("image_path")
            if path:
                image_use.setdefault(path, set()).add(item["item_key"])
    duplicate_image = next((p for p, used in image_use.items() if len(used) > 1), None)

    sn_values: dict[str, dict] = {}
    for item in sn_items:
        caps = by_item.get(item["item_key"], [])
        if not caps:
            continue
        if not _quality_ok(caps[-1]):
            add(f"sn:{item['item_key']}", item["label"], "warn", "本次照片质量不足，未参与比对")
            continue
        best: dict | None = None
        for cap in caps:
            res = by_capture.get(cap["id"])
            if _acceptable(cap, res):
                if best is None or float(res.get("score") or 0) > float(best.get("score") or 0):
                    best = res
        if best:
            m = manual.get(best["capture_id"]) or {}
            applied = m.get("action") == "correct" and (m.get("corrected_sn") or "").strip()
            eff = (m.get("corrected_sn") or "").strip() if applied else (best.get("predicted_sn") or "").strip()
            sn_values[item["item_key"]] = {
                "sn": eff,
                "manual": bool(applied),
                "score": best.get("score"),
                "candidates": [] if applied else best.get("candidates") or [],
                "original": best.get("predicted_sn") or "",
            }
            note = "（人工修正）" if applied else "（模型预测）"
            add(
                f"sn:{item['item_key']}",
                f"{item['label']} 识别",
                "pass",
                f"有效 SN {eff} {note}（模型分 {best.get('score')}，非正确概率）",
            )
        else:
            add(
                f"sn:{item['item_key']}",
                f"{item['label']} 识别",
                "warn",
                "已判废，请重新拍摄" if (manual.get(caps[-1]["id"]) or {}).get("action") == "reject" else "未识别出可核验的序列号",
                "undetermined",
                f"重拍「{item['label']}」，让 SN 占满画面宽度、避开反光",
            )

    if duplicate_image:
        add(
            "evidence_independence",
            "证据独立性",
            "warn",
            "包装与机身使用了同一张原始照片，不能互相作为独立证据",
            "capture_quality",
            "分别用各自的原图重拍两侧，不要复用同一张照片",
        )

    if len(sn_values) >= 2:
        values = {k: v["sn"] for k, v in sn_values.items()}
        unique = set(values.values())
        pairs = " / ".join(f"{item['label']} {values[item['item_key']]}" for item in sn_items if item["item_key"] in values)
        if len(unique) == 1:
            add("dual_consistency", "双码一致性", "pass", f"两侧一致：{pairs}")
        else:
            # 候选交集：用 None 初始化，空交集保持为空（不能退回某一侧而误判为“有共同候选”）
            shared = None
            for entry in sn_values.values():
                cands = {
                    c.get("sn")
                    for c in (entry.get("candidates") or [])
                    if c.get("sn") and float(c.get("ocr_score") or 0) >= 0.6
                }
                shared = cands if shared is None else (shared & cands)
            if shared:
                add(
                    "dual_consistency",
                    "双码一致性",
                    "warn",
                    f"两侧首选不一致（{pairs}），但两侧都读到候选 {'、'.join(sorted(shared))}，可能是识别选错",
                    "upstream_data",
                    "点开两侧候选，人工确认同一串号后重新判定",
                )
            else:
                add(
                    "dual_consistency",
                    "双码一致性",
                    "fail",
                    f"两侧不一致：{pairs}",
                    "source_mismatch",
                    "核对实物与包装是否配套；若确属不配套，按退换货流程处理",
                )
    elif len(sn_values) == 1:
        add(
            "dual_consistency",
            "双码一致性",
            "warn",
            "只有一侧通过接受条件，无法比较（另一侧缺失或未达接受条件）",
            "missing_content",
            "补齐另一侧后可读的 SN 后系统会自动比较",
        )

    # 3) 同框证据：候选位置存在 ≠ 已确认包装+机身；对象身份需人工确认 → review
    coframe_items = [i for i in items if i["kind"] == "coframe" and i["required"]]
    for item in coframe_items:
        caps = by_item.get(item["item_key"], [])
        if caps and not _quality_ok(caps[-1]):
            continue
        ok = any(((c.get("quality") or {}).get("coframe") or {}).get("both_found") for c in caps)
        if ok and (manual.get(caps[-1]["id"]) or {}).get("action") == "coframe":
            add("coframe_evidence", "同框证据", "pass", "已人工核对包装与机身同时入镜")
        elif ok:
            add(
                "coframe_evidence",
                "同框证据",
                "warn",
                "已拍摄含两处候选的原始照片；但两处候选分别是否为包装/机身需人工核对确认",
                "undetermined",
                "请对照原图核实包装与机身是否同时入镜",
            )
        else:
            add(
                "coframe_evidence",
                "同框证据",
                "fail",
                "没有一张照片同时包含两处 SN 候选（不允许拼接替代）",
                "missing_content",
                "后退取全景，让包装与机身同时进入画面",
            )

    statuses = [c["status"] for c in checks]
    if "fail" in statuses:
        hard = any(c.get("attribution") == "source_mismatch" for c in checks)
        status = "fail" if hard else "review"
    elif "warn" in statuses:
        status = "review"
    else:
        status = "pass"

    for check in checks:
        if check["key"] == "dual_consistency" and len(sn_values) < 2:
            continue
        if check["key"] == "coframe_evidence" and not any(by_item.get(item["item_key"]) for item in coframe_items):
            continue
        if check["status"] in ("fail", "warn") and check.get("attribution"):
            reasons.append(
                {
                    "attribution": check["attribution"],
                    "label": ATTRIBUTIONS[check["attribution"]],
                    "check": check["key"],
                    "detail": check["detail"],
                    "next_action": check.get("next_action", ""),
                }
            )

    if not reasons and status == "pass":
        headline = "材料齐全，标识一致，可提交官方核验"
    elif status == "fail":
        headline = "两侧标识不一致，请勿提交"
    else:
        headline = "还需补齐材料或重拍，当前不建议提交"

    return {
        "status": status,
        "headline": headline,
        "checks": checks,
        "reasons": reasons,
        "summary": {
            "pass": sum(1 for c in checks if c["status"] == "pass"),
            "warn": sum(1 for c in checks if c["status"] == "warn"),
            "fail": sum(1 for c in checks if c["status"] == "fail"),
            # 模型统计口径：人工修正不计入模型成功；单列 human_corrected / pending_review
            "model_ok": sum(1 for v in sn_values.values() if not v["manual"]),
            "human_corrected": sum(1 for v in sn_values.values() if v["manual"]),
            "pending_review": sum(1 for i in sn_items if i["item_key"] not in sn_values),
        },
    }


def persist(task_id: str, decision: dict) -> int:
    with db.conn() as connection:
        result = connection.execute(
            db.decisions.insert().values(
                task_id=task_id,
                status=decision["status"],
                checks=db.jdump(decision["checks"]),
                reasons=db.jdump(decision["reasons"]),
                created_at=db.now_iso(),
            )
        )
        db.audit(connection, task_id, "decide", {"status": decision["status"]})
        return int(result.inserted_primary_key[0])
