"""SN 判定与评测核心。

本模块实现 SN 规范化、单码判定、字符错误率（CER）和双码判定。

设计原则：
- 默认只去首尾空白。是否忽略大小写、内部空格、连字符由 SNPolicy 决定，
  必须根据实际 SN 规范配置，不自动猜测。
- 严禁将 I/1、O/0、B/8 视作同一字符（不做易混淆字符等价）。
- predicted_sn 必须由独立的 SN 提取模块产生，不得用真值在候选中搜索。
- 真值只用于评测，不进入线上决策函数。
- 正常无检测文字与引擎报错是不同状态（no_prediction vs error）。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Iterable


@dataclass(frozen=True)
class SNPolicy:
    """SN 规范化策略。

    默认策略：大小写敏感、保留内部空格、保留连字符，仅去首尾空白。
    """

    case_sensitive: bool = True
    remove_internal_spaces: bool = False
    remove_hyphens: bool = False


def normalize_sn(value: str, policy: SNPolicy) -> str:
    """按策略规范化 SN 字符串。

    参数:
        value: 原始 SN 字符串。
        policy: 规范化策略。

    返回:
        规范化后的 SN 字符串。

    抛出:
        TypeError: value 不是字符串。
    """
    if not isinstance(value, str):
        raise TypeError("SN must be a string")

    normalized = value.strip()
    if policy.remove_internal_spaces:
        normalized = "".join(normalized.split())
    if policy.remove_hyphens:
        normalized = normalized.replace("-", "")
    if not policy.case_sensitive:
        normalized = normalized.upper()
    return normalized


def evaluate_sn(
    true_sn: str,
    predicted_sn: str | None,
    policy: SNPolicy = SNPolicy(),
) -> dict:
    """判定单个 SN 预测是否与真值完全一致。

    严格整串比较，不做子串匹配、不做易混淆字符等价。
    is_success 等价于 is_exact（预测非空且与真值完全相同）。

    参数:
        true_sn: 真值 SN。
        predicted_sn: 预测 SN，None 表示无预测。
        policy: 规范化策略。

    返回:
        包含 expected、predicted、is_exact、is_success、status 的字典。

    抛出:
        ValueError: 真值为空（标注错误）。
        TypeError: 真值或预测不是字符串类型（预测允许 None）。
    """
    expected = normalize_sn(true_sn, policy)
    if not expected:
        raise ValueError("Ground-truth SN must not be empty")

    if predicted_sn is None:
        predicted = ""
    else:
        predicted = normalize_sn(predicted_sn, policy)

    is_exact = bool(predicted) and predicted == expected
    return {
        "expected": expected,
        "predicted": predicted,
        "is_exact": is_exact,
        "is_success": is_exact,
        "status": "ok" if predicted else "no_prediction",
    }


def edit_distance(a: str, b: str) -> int:
    """计算两个字符串的 Levenshtein 编辑距离（插入/删除/替换各 1）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)

    # 滚动数组，空间 O(len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def char_error_rate(
    true_sn: str,
    predicted_sn: str | None,
    policy: SNPolicy = SNPolicy(),
) -> dict:
    """计算单条 SN 的字符错误率。

    CER = edit_distance(predicted, expected) / len(expected)。
    真值为空是标注错误。无预测时 CER = 1.0（全部缺失）。

    返回:
        包含 expected、predicted、edit_distance、cer、status 的字典。
    """
    expected = normalize_sn(true_sn, policy)
    if not expected:
        raise ValueError("Ground-truth SN must not be empty")

    predicted = "" if predicted_sn is None else normalize_sn(predicted_sn, policy)
    dist = edit_distance(predicted, expected)
    cer = dist / len(expected)
    return {
        "expected": expected,
        "predicted": predicted,
        "edit_distance": dist,
        "cer": cer,
        "status": "ok" if predicted else "no_prediction",
    }


# ---------------------------------------------------------------------------
# 双码判定
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DualCodeResult:
    """双码（包装 + 机身）判定结果。

    is_dual_success: 两侧分别整串正确才为 True。
    decision: match / mismatch / review。
        - match: 两侧都有非空预测且完全一致。
        - mismatch: 两侧都有非空预测但不一致。
        - review: 至少一侧缺失预测，或无法判定。
    """

    packaging: dict
    body: dict
    is_dual_success: bool
    decision: str

    def to_dict(self) -> dict:
        return {
            "packaging": self.packaging,
            "body": self.body,
            "is_dual_success": self.is_dual_success,
            "decision": self.decision,
        }


def evaluate_dual_code(
    true_packaging_sn: str,
    true_body_sn: str,
    predicted_packaging_sn: str | None,
    predicted_body_sn: str | None,
    policy: SNPolicy = SNPolicy(),
) -> DualCodeResult:
    """判定双码（包装 SN + 机身 SN）。

    包装和机身分别独立判定，严禁相互补全。
    只有两侧分别整串正确，is_dual_success 才为 True。

    decision:
        - match: 两侧预测都非空且规范化后完全一致。
        - mismatch: 两侧预测都非空但不一致。
        - review: 至少一侧无预测。
    """
    pkg = evaluate_sn(true_packaging_sn, predicted_packaging_sn, policy)
    body = evaluate_sn(true_body_sn, predicted_body_sn, policy)

    is_dual_success = pkg["is_success"] and body["is_success"]

    pkg_has = bool(pkg["predicted"])
    body_has = bool(body["predicted"])
    if pkg_has and body_has:
        decision = "match" if pkg["predicted"] == body["predicted"] else "mismatch"
    else:
        decision = "review"

    return DualCodeResult(
        packaging=pkg,
        body=body,
        is_dual_success=is_dual_success,
        decision=decision,
    )


def policy_to_dict(policy: SNPolicy) -> dict:
    """将 SNPolicy 序列化为可 JSON 序列化的字典。"""
    return asdict(policy)
