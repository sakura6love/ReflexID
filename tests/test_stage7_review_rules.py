"""第七阶段：人工复核不得绕过规则 + 补拍后旧复核不错误继承（纯 decide 逻辑）。"""

from __future__ import annotations

from backend.product.decide import decide


def _cap(cid, item, level="ok", coframe_ok=None):
    q = {"verdict": {"level": level}}
    if coframe_ok is not None:
        q["coframe"] = {"both_found": coframe_ok}
    return {"id": cid, "item_key": item, "quality": q, "image_path": "p_" + cid}


def _res(cid, item, sn, score=0.9, status="ok"):
    return {"capture_id": cid, "item_key": item, "predicted_sn": sn, "score": score,
            "status": status, "candidates": []}


def test_manual_cannot_bypass_bad_quality():
    items = [{"item_key": "package_sn", "kind": "sn", "required": 1, "label": "P"}]
    caps = [_cap("c1", "package_sn", level="bad")]
    results = [_res("c1", "package_sn", "PF5VLFT4")]
    reviews = {"c1": {"action": "correct", "corrected_sn": "PF5VLFT4"}}
    d = decide({"id": "t"}, items, caps, results, reviews)
    # 质量不合格 → 不接受，人工修正不能把它变成有效识别
    assert d["summary"]["model_ok"] == 0
    assert d["summary"]["human_corrected"] == 0
    assert d["summary"]["pending_review"] == 1


def test_manual_cannot_bypass_missing_required():
    items = [
        {"item_key": "package_sn", "kind": "sn", "required": 1, "label": "P"},
        {"item_key": "body_sn", "kind": "sn", "required": 1, "label": "B"},
    ]
    caps = [_cap("c1", "package_sn")]
    results = [_res("c1", "package_sn", "PF5VLFT4")]
    reviews = {"c1": {"action": "correct", "corrected_sn": "PF5VLFT4"}}
    d = decide({"id": "t"}, items, caps, results, reviews)
    # 缺 body_sn 必拍项 → 仍 fail/review，人工复核不能补足缺失材料
    assert any(c["key"] == "present:body_sn" and c["status"] == "fail" for c in d["checks"])
    assert d["status"] != "pass"


def test_manual_cannot_bypass_coframe():
    items = [{"item_key": "coframe", "kind": "coframe", "required": 1, "label": "同框"}]
    caps = [_cap("cf", "coframe", coframe_ok=False)]
    results = []
    reviews = {"cf": {"action": "confirm", "corrected_sn": ""}}
    d = decide({"id": "t"}, items, caps, results, reviews)
    assert any(c["key"] == "coframe_evidence" and c["status"] == "fail" for c in d["checks"])


def test_retake_manual_not_inherited_to_other_capture():
    items = [{"item_key": "package_sn", "kind": "sn", "required": 1, "label": "P"}]
    caps = [_cap("cA", "package_sn"), _cap("cB", "package_sn")]
    results = [_res("cA", "package_sn", "PF5VLFT4", score=0.5), _res("cB", "package_sn", "PF5VLFT5", score=0.9)]
    reviews = {"cA": {"action": "correct", "corrected_sn": "PF5VLFT6"}}
    d = decide({"id": "t"}, items, caps, results, reviews)
    # 最佳为 cB(.9)，cA 的人工修正不应作用到 cB
    pass_check = next(c for c in d["checks"] if c["key"] == "sn:package_sn")
    assert "PF5VLFT5" in pass_check["detail"] and "PF5VLFT6" not in pass_check["detail"]
    assert d["summary"]["model_ok"] == 1 and d["summary"]["human_corrected"] == 0


def test_manual_applies_only_to_its_own_capture():
    items = [{"item_key": "package_sn", "kind": "sn", "required": 1, "label": "P"}]
    caps = [_cap("cA", "package_sn"), _cap("cB", "package_sn")]
    results = [_res("cA", "package_sn", "PF5VLFT4", score=0.9), _res("cB", "package_sn", "PF5VLFT5", score=0.1)]
    reviews = {"cA": {"action": "correct", "corrected_sn": "PF5VLFT6"}}
    d = decide({"id": "t"}, items, caps, results, reviews)
    pass_check = next(c for c in d["checks"] if c["key"] == "sn:package_sn")
    assert "PF5VLFT5" in pass_check["detail"]
    assert "PF5VLFT6" not in pass_check["detail"]
    assert d["summary"]["human_corrected"] == 0
    assert d["summary"]["model_ok"] == 1


def test_latest_photo_replaces_failed_capture_in_both_directions():
    item = dict(item_key="package_sn", kind="sn", required=True, label="包装")
    good = dict(id="current", item_key="package_sn", quality={"verdict": {"level": "ok"}})
    bad = dict(id="blurred", item_key="package_sn", quality={"verdict": {"level": "bad"}})
    results = [dict(capture_id="current", status="ok", predicted_sn="PF5VLFT4", score=.95)]
    accepted = decide({}, [item], [bad, good], results)
    assert not any(reason["attribution"] == "capture_quality" for reason in accepted["reasons"])
    assert accepted["summary"]["model_ok"] == 1
    failed = decide({}, [item], [good, bad], results)
    assert failed["summary"]["model_ok"] == 0
    assert [reason["attribution"] for reason in failed["reasons"]] == ["capture_quality"]


def test_duplicate_upload_with_different_filenames_blocks_pass():
    items = [dict(item_key=key, kind="sn", required=True, label=key) for key in ("box", "body")]
    captures = [_cap(key, key) for key in ("box", "body")]
    for capture in captures:
        capture["quality"]["image_sha256"] = "same-file"
    results = [_res(key, key, "PF5VLFT4") for key in ("box", "body")]
    outcome = decide({}, items, captures, results)
    assert outcome["status"] == "review"
    assert any(reason["check"] == "evidence_independence" for reason in outcome["reasons"])


def test_manual_entry_and_coframe_need_current_evidence():
    items = [dict(item_key=key, kind="sn", required=True, label=key) for key in ("box", "body")]
    items.append(dict(item_key="both", kind="coframe", required=True, label="同框"))
    captures = [_cap("box", "box"), _cap("body", "body"), _cap("both", "both", coframe_ok=True)]
    results = [_res("box", "box", "PF5VLFT4"), _res("body", "body", "", status="empty")]
    reviews = {"body": {"action": "correct", "corrected_sn": "PF5VLFT4"}}
    assert decide({}, items, captures, results, reviews)["status"] == "review"
    reviews["both"] = {"action": "coframe"}
    outcome = decide({}, items, captures, results, reviews)
    assert outcome["status"] == "pass"
    assert outcome["summary"]["human_corrected"] == outcome["summary"]["model_ok"] == 1
    captures.append(_cap("replacement", "both", coframe_ok=True))
    assert decide({}, items, captures, results, reviews)["status"] == "review"

