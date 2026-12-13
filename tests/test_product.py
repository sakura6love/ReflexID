"""产品层单测：模板/候选字面/决策口径。

这些测试刻意不加载 OCR 模型，也不碰数据库：
决策逻辑必须能在没有推理服务的情况下被验证。
"""

from __future__ import annotations

from backend.product import rules
from backend.product.analyzer import plausible_sn, sn_like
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
