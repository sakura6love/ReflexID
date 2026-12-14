"""产品层单测：模板/候选字面/决策口径。

这些测试刻意不加载 OCR 模型，也不碰数据库：
决策逻辑必须能在没有推理服务的情况下被验证。
"""

from __future__ import annotations

from backend.product import rules
from backend.product.analyzer import candidates_from_detections, interpret, plausible_sn, sn_like
from backend.product.decide import decide

ITEMS = [
    {"item_key": "package_sn", "label": "包装箱标签", "kind": "sn", "required": True},
    {"item_key": "body_sn", "label": "机身铭牌", "kind": "sn", "required": True},
    {"item_key": "coframe", "label": "包装与机身同框", "kind": "coframe", "required": True},
]


def _capture(item: str, sn: str | None, level: str = "ok", score: float = 0.9) -> dict:
    return {
        "id": f"cap-{item}-{sn}",
        "item_key": item,
        "mode": "single",
        "quality": {"verdict": {"level": level, "issues": [], "metrics": {}}},
        "result": {
            "status": "ok" if sn else "empty",
            "predicted_sn": sn or "",
            "score": score if sn else 0.0,
            "candidates": [{"sn": sn, "ocr_score": score}] if sn else [],
        },
    }


def test_templates_keep_two_independent_sn_regions() -> None:
    for template in rules.TEMPLATES:
        keys = [item["key"] for item in template["items"]]
        assert len(keys) == len(set(keys))
        kinds = {item["key"]: item["kind"] for item in template["items"]}
        # 包装与机身必须是两个独立采集项，不允许合并成一项
        assert kinds.get("package_sn") == "sn"
        assert kinds.get("body_sn") == "sn"


def test_plausible_sn_rejects_ocr_garbage() -> None:
    assert plausible_sn("PF5VLFT4") is True
    assert plausible_sn("5CD5288L4K") is True
    # server 模型在侧转标签 0° 上真实吐过的乱码，必须被判为不可信
    for junk in ("AALARREN", "ARLARRR", "SRRTRE", "SRLARREEN", "ABC"):
        assert plausible_sn(junk) is False


def test_sn_like_demotes_wifi_address() -> None:
    hit = sn_like("MAC: 2C3AE8D1F437")
    assert hit is not None
    _, score = hit
    assert score < 0.5, "MAC/长十六进制串不应拿高分"


def _decide(captures: list[dict]) -> dict:
    return decide(
        task={"id": "t1"},
        items=ITEMS,
        captures=captures,
        results=[
            dict(cap["result"], capture_id=cap["id"]) for cap in captures
        ],
    )


def test_missing_side_is_review_not_pass() -> None:
    out = _decide([_capture("package_sn", "PF5VLFT4")])
    assert out["status"] == "review"
    assert any(check["status"] == "fail" for check in out["checks"])


def test_two_sides_consistent_still_review_without_coframe() -> None:
    out = _decide([_capture("package_sn", "PF5VLFT4"), _capture("body_sn", "PF5VLFT4")])
    assert out["status"] == "review"
    assert any(
        check["status"] == "fail" and "同框" in check["label"] for check in out["checks"]
    )


def test_mismatched_sides_fail_with_source_mismatch() -> None:
    out = _decide(
        [
            _capture("package_sn", "PF5VLFT4"),
            _capture("body_sn", "PF5VLFT5"),
            {**_capture("coframe", None), "quality": {"verdict": {"level": "ok"}, "coframe": {"both_found": True}}},
        ]
    )
    assert out["status"] == "fail"
    assert any(reason["attribution"] == "source_mismatch" for reason in out["reasons"])


def test_blank_prediction_never_counts_as_consistent() -> None:
    out = _decide([_capture("package_sn", ""), _capture("body_sn", "")])
    assert out["status"] != "pass"


# ---------------------------------------------------------------------------
# 同框识别 / 候选去重 / 接受条件（本轮 P0 修复）
# ---------------------------------------------------------------------------


def _det(text: str, cx: float, cy: float, score: float = 0.9, size: int = 1000) -> dict:
    x0, y0 = int(cx * size - 40), int(cy * size - 10)
    x1, y1 = x0 + 80, y0 + 20
    return {"text": text, "score": score, "quad": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}


def test_candidates_keep_same_sn_different_positions() -> None:
    dets = [_det("PF5VLFT4", 0.2, 0.2), _det("PF5VLFT4", 0.8, 0.8)]
    cands = candidates_from_detections(dets, 1000, 1000)
    assert len(cands) == 2, "相同 SN 出现在不同物理位置必须分别保留"


def test_same_label_multi_numbers_is_one_region() -> None:
    # 同一标签附近两个不同编号 -> 聚为一处 -> 同框候选不足，不能算两处
    dets = [_det("PF5VLFT4", 0.5, 0.5), _det("PF5VLFT5", 0.52, 0.5)]
    cands = candidates_from_detections(dets, 1000, 1000)
    facts = interpret(cands, dets, "coframe", 1000, 1000)
    assert facts["coframe_candidates"]["count"] < 2
    assert facts["both_found"] is False


def test_two_positions_present() -> None:
    dets = [_det("PF5VLFT4", 0.2, 0.3), _det("PF5VLFT4", 0.8, 0.7)]
    cands = candidates_from_detections(dets, 1000, 1000)
    facts = interpret(cands, dets, "coframe", 1000, 1000)
    assert facts["coframe_candidates"]["present"] is True


def _coframe_cap() -> dict:
    cap = _capture("coframe", None)
    cap["quality"] = {"verdict": {"level": "ok"}, "coframe": {"both_found": True}}
    return cap


def test_coframe_identity_not_confirmed_review() -> None:
    out = _decide([_capture("package_sn", "PF5VLFT4"), _capture("body_sn", "PF5VLFT4"), _coframe_cap()])
    assert out["status"] == "review", "同框候选存在但对象身份未确认，应为 review 而非 pass"
    assert any(c["key"] == "coframe_evidence" and c["status"] == "warn" for c in out["checks"])


def test_garbage_side_not_compared_as_mismatch() -> None:
    caps = [_capture("package_sn", "PF5VLFT4"), _capture("body_sn", "AALARREN"), _coframe_cap()]
    out = _decide(caps)
    assert out["status"] == "review"
    assert out["status"] != "fail", "乱码不应被判成真实的两侧不一致"


def test_bad_quality_not_accepted() -> None:
    caps = [_capture("package_sn", "PF5VLFT4"), _capture("body_sn", "PF5VLFT4", level="bad"), _coframe_cap()]
    out = _decide(caps)
    assert any(c["key"] == "sn:body_sn" and c["status"] == "warn" for c in out["checks"])


def test_duplicate_image_evidence_flagged() -> None:
    p = _capture("package_sn", "PF5VLFT4")
    p["image_path"] = "same.jpg"
    b = _capture("body_sn", "PF5VLFT4")
    b["image_path"] = "same.jpg"
    out = _decide([p, b])
    assert any(c["key"] == "evidence_independence" for c in out["checks"])


def test_candidate_intersection_no_false_shared() -> None:
    p = _capture("package_sn", "PF5VLFT4")
    p["result"]["candidates"] = [{"sn": "PF5VLFT4", "ocr_score": 0.9}]
    b = _capture("body_sn", "PF5VLFT5")
    b["result"]["candidates"] = [{"sn": "PF5VLFT5", "ocr_score": 0.9}]
    out = _decide([p, b])
    assert any(r["attribution"] == "source_mismatch" for r in out.get("reasons", [])), \
        "空交集不能回退成“有共同候选”，应判两侧不一致"


def test_serial_candidates_reject_unreliable_text():
    from backend.product.scanner import _serial_candidates

    valid = dict(sn="PF5VLFT4", heuristic=.8, ocr_score=.92)
    pool = [dict(valid, sn="AALARREN"), dict(valid, heuristic=.15),
            dict(valid, ocr_score=.31), valid]
    assert _serial_candidates(pool) == [valid]
