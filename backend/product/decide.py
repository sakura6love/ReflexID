"""核验决策：把采集结果翻译成「可提交 / 需补拍 / 不一致」与失败归因。

原则：
- 只有两侧都独立识别成功且一致，才可能判 pass；缺少一侧一律 review。
- 明确不一致是硬失败（source_mismatch），因为这会带来退单/骗补风险。
- 归因只给五类，且「官方口径不符」类只提示人工核对，不猜规则。
"""

from __future__ import annotations

from . import db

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
        out.setdefault(cap["item_key"], []).append(cap)
    return out


def _results_by_capture(results: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for res in results:
        out[res["capture_id"]] = res
    return out


def decide(task: dict, items: list[dict], captures: list[dict], results: list[dict]) -> dict:
    by_item = _captures_by_item(captures)
    by_capture = _results_by_capture(results)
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

    # 2) 两侧 SN 独立识别后的一致性
    sn_items = [i for i in items if i["kind"] == "sn"]
    sn_values: dict[str, dict] = {}
    for item in sn_items:
        caps = by_item.get(item["item_key"], [])
        best: dict | None = None
        for cap in caps:
            res = by_capture.get(cap["id"])
            if not res:
                continue
            if res["status"] == "ok" and res.get("predicted_sn"):
                if best is None or float(res.get("score") or 0) > float(best.get("score") or 0):
                    best = res
        if best:
            sn_values[item["item_key"]] = best
            add(
                f"sn:{item['item_key']}",
                f"{item['label']} 识别",
                "pass",
                f"识别为 {best['predicted_sn']}（模型分 {best.get('score')}）",
            )
        else:
            add(
                f"sn:{item['item_key']}",
                f"{item['label']} 识别",
                "warn",
                "没有拿到可用的 SN 结果",
                "capture_quality",
                f"重新拍摄「{item['label']}」，让 SN 占满画面宽度",
            )

    if len(sn_values) >= 2:
        values = {k: v["predicted_sn"] for k, v in sn_values.items()}
        unique = set(values.values())
        pairs = " / ".join(f"{k}={v}" for k, v in values.items())
        if len(unique) == 1:
            add("dual_consistency", "双码一致性", "pass", f"两侧一致：{pairs}")
        else:
            # 单侧「最高分候选」可能挑错（例如把 MAC 地址当 SN）。
            # 如果两侧的候选里存在同一个串号，更可能是选错而非真的不配套，
            # 这时给「需人工确认」而不是直接判退单。
            shared: set[str] = set()
            for res in sn_values.values():
                cands = {
                    c.get("sn")
                    for c in (res.get("candidates") or [])
                    if c.get("sn") and float(c.get("ocr_score") or 0) >= 0.6
                }
                shared = cands if not shared else (shared & cands)
            if shared:
                add(
                    "dual_consistency",
                    "双码一致性",
                    "warn",
                    f"两侧首选不一致（{pairs}），但都读到了候选 {'、'.join(sorted(shared))}，可能是识别选错",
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
            "只有一侧识别成功，无法比较",
            "missing_content",
            "补齐另一侧 SN 后系统会自动比较",
        )

    # 3) 同框证据
    coframe_items = [i for i in items if i["kind"] == "coframe" and i["required"]]
    for item in coframe_items:
        caps = by_item.get(item["item_key"], [])
        ok = False
        for cap in caps:
            q = cap.get("quality") or {}
            if (q.get("coframe") or {}).get("both_found"):
                ok = True
                break
        add(
            "coframe_evidence",
            "同框证据",
            "pass" if ok else "fail",
            "已有同时包含两处 SN 的原始照片" if ok else "没有一张照片同时包含两处 SN",
            "" if ok else "missing_content",
            "" if ok else "后退取全景，让包装与机身同时进入画面（不允许拼接）",
        )

    # 4) 亮屏等属性材料
    for item in items:
        if item["kind"] != "attr" or not item["required"]:
            continue
        caps = by_item.get(item["item_key"], [])
        add(
            f"attr:{item['item_key']}",
            item["label"],
            "pass" if caps else "fail",
            "已提供" if caps else "缺少该材料",
            "" if caps else "missing_content",
            "" if caps else f"补拍「{item['label']}」",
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
