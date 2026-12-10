"""多帧 SN 核验（实验性）。

第一版实现保守的整串候选汇总，不将按位置直接投票称为"序列对齐"。

设计要点:
    - 原始帧身份、预测、权重绑定为一条 FrameEvidence，统一去重。
    - 去重规则：同一 frame_id 只算一次（同帧不同增强版本不重复投票）；
      不同 frame_id 但图像内容哈希相同（重复文件）也只算一次。
    - 权重随证据一起保留，避免"去重后证据与原始权重列表长度不一致"。
    - 所有接受分支必须同时满足: 最小支持帧数 AND 最小共识比例，
      且无平票、无长度冲突；否则 review。
    - 单侧汇总状态用 accepted / review；双侧比较后才输出 match / mismatch / review。
    - 多帧一致性只是启发式指标；重复的系统性错误也会一致。
    - 未经真实验证的阈值保持配置化，输出标注为实验性建议。
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np


@dataclass
class FrameEvidence:
    """单帧证据（帧身份 + 预测 + 权重绑定为一条记录）。"""

    frame_id: str
    candidate: str
    score: float = 0.0
    weight: float = 1.0
    content_hash: str = ""


@dataclass
class FusionConfig:
    """融合配置（实验性阈值，未经真实验证）。"""

    min_support_frames: int = 2
    min_consensus_ratio: float = 0.6
    # 全零权重策略: 视为等权
    zero_weight_policy: str = "equal"


@dataclass
class FusionResult:
    """单侧多帧融合结果。

    status: accepted / review（单侧汇总状态）。
    仅 status == "accepted" 时 final_candidate 才可作为可信最终预测。
    """

    final_candidate: str = ""
    status: str = "review"  # accepted / review
    candidates: list[dict] = field(default_factory=list)
    support_frames: list[str] = field(default_factory=list)
    unique_frame_count: int = 0
    notes: list[str] = field(default_factory=list)
    experimental: bool = True

    def to_dict(self) -> dict:
        return {
            "final_candidate": self.final_candidate,
            "status": self.status,
            "candidates": list(self.candidates),
            "support_frames": list(self.support_frames),
            "unique_frame_count": self.unique_frame_count,
            "notes": list(self.notes),
            "experimental": self.experimental,
        }


def _content_hash(image: np.ndarray | None) -> str:
    """计算图像内容哈希，用于去重。"""
    if image is None:
        return ""
    return hashlib.md5(image.tobytes()).hexdigest()


def collect_evidence(
    frame_results: Sequence[tuple],
) -> list[FrameEvidence]:
    """收集多帧证据，统一按 frame_id 去重并按内容哈希去重。

    参数:
        frame_results: [(frame_id, candidate, score, image), ...] 或
                       [(frame_id, candidate, score, image, weight), ...]

    去重:
        - 同一 frame_id 只保留第一条（同帧不同增强版本只算一次）。
        - 不同 frame_id 但图像内容哈希相同（重复文件）也只算一次。

    返回:
        去重后的 FrameEvidence 列表（权重随记录保留）。
    """
    seen_frames: set[str] = set()
    seen_hashes: set[str] = set()
    evidences: list[FrameEvidence] = []

    for item in frame_results:
        if len(item) == 5:
            frame_id, candidate, score, image, weight = item
        else:
            frame_id, candidate, score, image = item
            weight = 1.0

        if frame_id in seen_frames:
            continue
        ch = _content_hash(image)
        if ch and ch in seen_hashes:
            continue

        seen_frames.add(frame_id)
        if ch:
            seen_hashes.add(ch)
        evidences.append(
            FrameEvidence(
                frame_id=frame_id,
                candidate=candidate,
                score=float(score),
                weight=float(weight),
                content_hash=ch,
            )
        )

    return evidences


def fuse_candidates(
    evidences: list[FrameEvidence],
    config: FusionConfig = FusionConfig(),
) -> FusionResult:
    """单侧保守整串候选汇总。

    返回 status: accepted / review。所有接受分支同时满足:
        - best.support_count >= min_support_frames
        - best.support_count / unique_frame_count >= min_consensus_ratio
        - best 严格领先第二候选（无平票）
        - 所有候选长度一致（无长度冲突）
    权重来自各 FrameEvidence.weight（随证据绑定，不单独传入）。
    """
    notes: list[str] = []
    n_total = len(evidences)

    if n_total == 0:
        return FusionResult(status="review", notes=["无证据"])

    # 权重校验（绑定在 evidence 上）
    weights = [ev.weight for ev in evidences]
    if any(not np.isfinite(w) for w in weights):
        raise ValueError("权重包含非有限值")
    if any(w < 0 for w in weights):
        raise ValueError("权重包含负数")
    if all(w == 0 for w in weights):
        notes.append(f"全零权重，按策略 {config.zero_weight_policy} 处理")
        if config.zero_weight_policy == "equal":
            for ev in evidences:
                ev.weight = 1.0

    nonempty = [ev for ev in evidences if ev.candidate]
    if not nonempty:
        return FusionResult(
            unique_frame_count=n_total,
            status="review",
            notes=notes + ["所有帧候选为空"],
        )

    # 按候选字符串汇总支持
    candidate_support: dict[str, list[str]] = defaultdict(list)
    candidate_weight: dict[str, float] = defaultdict(float)
    for ev in evidences:
        if ev.candidate:
            candidate_support[ev.candidate].append(ev.frame_id)
            candidate_weight[ev.candidate] += ev.weight

    candidates_info = [
        {
            "candidate": c,
            "support_frames": list(support),
            "support_count": len(support),
            "weight": candidate_weight[c],
        }
        for c, support in sorted(
            candidate_support.items(),
            key=lambda x: (-len(x[1]), -candidate_weight[x[0]]),
        )
    ]

    best = candidates_info[0]
    best_candidate = best["candidate"]
    best_support = best["support_count"]
    consensus = best_support / n_total

    # 统一接受条件（所有分支都检查支持数与共识比例）
    reasons: list[str] = []
    if best_support < config.min_support_frames:
        reasons.append(
            f"支持帧数 {best_support} < 最小 {config.min_support_frames}"
        )
    if consensus < config.min_consensus_ratio:
        reasons.append(f"共识比例 {consensus:.2f} < 阈值 {config.min_consensus_ratio}")
    if len(candidates_info) > 1 and best_support <= candidates_info[1]["support_count"]:
        reasons.append("存在平票/未严格领先的候选")
    lengths = {len(c) for c in candidate_support}
    if len(lengths) > 1:
        reasons.append(f"候选长度不一致: {sorted(lengths)}")

    status = "accepted" if not reasons else "review"
    notes.extend(reasons)

    return FusionResult(
        final_candidate=best_candidate,
        status=status,
        candidates=candidates_info,
        support_frames=best["support_frames"],
        unique_frame_count=n_total,
        notes=notes,
    )


def fuse_multiframe(
    frame_results: Sequence[tuple],
    config: FusionConfig = FusionConfig(),
) -> FusionResult:
    """多帧融合入口：收集证据（去重）+ 单侧汇总。"""
    evidences = collect_evidence(frame_results)
    return fuse_candidates(evidences, config)


def fuse_dual_code(
    pkg_frame_results: Sequence[tuple],
    body_frame_results: Sequence[tuple],
    config: FusionConfig = FusionConfig(),
) -> dict:
    """双侧比较：两侧各自单侧汇总 accepted 后才输出 match / mismatch，否则 review。

    包装和机身分别汇总，严禁相互补全。

    返回:
        {"packaging": <FusionResult dict>, "body": <FusionResult dict>, "decision": str}
        decision 取值: match / mismatch / review
    """
    pkg = fuse_multiframe(pkg_frame_results, config)
    body = fuse_multiframe(body_frame_results, config)
    if pkg.status != "accepted" or body.status != "accepted":
        decision = "review"
    else:
        decision = "match" if pkg.final_candidate == body.final_candidate else "mismatch"
    return {
        "packaging": pkg.to_dict(),
        "body": body.to_dict(),
        "decision": decision,
    }
