"""多帧核验测试。"""

from __future__ import annotations

import numpy as np

from backend.multiframe import (
    FrameEvidence,
    FusionConfig,
    collect_evidence,
    fuse_candidates,
    fuse_multiframe,
    fuse_dual_code,
)


def make_img(value: int = 0, shape=(10, 10)) -> np.ndarray:
    return np.ones(shape + (3,), dtype=np.uint8) * value


class TestCollectEvidence:
    def test_dedup_by_content(self):
        """同一内容的重复文件不充当独立多帧支持。"""
        img = make_img(100)
        results = [
            ("f1", "ABC", 0.9, img),
            ("f2", "ABC", 0.9, img),  # 同内容不同 frame_id -> 去重
            ("f3", "ABC", 0.8, make_img(200)),
        ]
        evidences = collect_evidence(results)
        assert len(evidences) == 2

    def test_dedup_by_frame_id(self):
        """同一 frame_id 的不同增强版本只算一次。"""
        results = [
            ("f1", "ABC", 0.9, make_img(100)),
            ("f1", "ABC", 0.9, make_img(200)),  # 同帧不同内容 -> 只算一次
        ]
        evidences = collect_evidence(results)
        assert len(evidences) == 1

    def test_none_image_not_deduped_by_hash(self):
        results = [
            ("f1", "ABC", 0.9, None),
            ("f2", "ABC", 0.9, None),
        ]
        evidences = collect_evidence(results)
        assert len(evidences) == 2

    def test_weight_bound_to_evidence(self):
        results = [("f1", "ABC", 0.9, None, 5.0)]
        evidences = collect_evidence(results)
        assert evidences[0].weight == 5.0


class TestFuseCandidates:
    def test_empty_evidence(self):
        r = fuse_candidates([])
        assert r.status == "review"

    def test_all_empty_candidates(self):
        evs = [
            FrameEvidence("f1", "", 0.9),
            FrameEvidence("f2", "", 0.8),
        ]
        r = fuse_candidates(evs)
        assert r.status == "review"

    def test_single_frame_review(self):
        """单帧证据支持数不足，需复核。"""
        evs = [FrameEvidence("f1", "ABC123", 0.9)]
        r = fuse_candidates(evs)
        assert r.status == "review"

    def test_unanimous_accepted(self):
        evs = [
            FrameEvidence("f1", "ABC123", 0.9),
            FrameEvidence("f2", "ABC123", 0.8),
            FrameEvidence("f3", "ABC123", 0.85),
        ]
        r = fuse_candidates(evs)
        assert r.status == "accepted"
        assert r.final_candidate == "ABC123"

    def test_tie_review(self):
        """平票需复核。"""
        evs = [
            FrameEvidence("f1", "ABC", 0.9),
            FrameEvidence("f2", "ABC", 0.9),
            FrameEvidence("f3", "XYZ", 0.8),
            FrameEvidence("f4", "XYZ", 0.8),
        ]
        r = fuse_candidates(evs)
        assert r.status == "review"

    def test_length_conflict_review(self):
        """长度冲突需复核。"""
        evs = [
            FrameEvidence("f1", "ABC", 0.9),
            FrameEvidence("f2", "ABC", 0.9),
            FrameEvidence("f3", "ABCDE", 0.8),
        ]
        r = fuse_candidates(evs)
        assert r.status == "review"
        assert any("长度" in n for n in r.notes)

    def test_majority_accepted(self):
        evs = [
            FrameEvidence("f1", "ABC123", 0.9),
            FrameEvidence("f2", "ABC123", 0.8),
            FrameEvidence("f3", "ABC123", 0.85),
            FrameEvidence("f4", "XYZ789", 0.7),
        ]
        r = fuse_candidates(evs)
        assert r.status == "accepted"

    def test_consensus_ratio_fail(self):
        """2 帧读出同码、8 帧为空：支持数达标但共识比例不足 -> review。"""
        evs = [FrameEvidence(f"f{i}", "", 0.9) for i in range(8)]
        evs.append(FrameEvidence("g1", "ABC123", 0.9))
        evs.append(FrameEvidence("g2", "ABC123", 0.9))
        r = fuse_candidates(evs)
        assert r.status == "review"
        assert r.unique_frame_count == 10

    def test_min_support_fail_multi_candidate(self):
        """多候选且支持数不足 -> review。"""
        cfg = FusionConfig(min_support_frames=3, min_consensus_ratio=0.5)
        evs = [
            FrameEvidence("f1", "ABC", 0.9),
            FrameEvidence("f2", "ABC", 0.9),
            FrameEvidence("f3", "XYZ", 0.8),
        ]
        r = fuse_candidates(evs, cfg)
        # ABC 支持 2 < 3 -> review
        assert r.status == "review"

    def test_experimental_flag(self):
        r = fuse_candidates([FrameEvidence("f1", "ABC", 0.9)])
        assert r.experimental is True


class TestWeights:
    def test_negative_weight_raises(self):
        evs = [FrameEvidence("f1", "ABC", 0.9, weight=-1.0)]
        with np.testing.assert_raises(ValueError):
            fuse_candidates(evs)

    def test_non_finite_raises(self):
        evs = [FrameEvidence("f1", "ABC", 0.9, weight=float("inf"))]
        with np.testing.assert_raises(ValueError):
            fuse_candidates(evs)

    def test_all_zero_equal_policy(self):
        evs = [
            FrameEvidence("f1", "ABC", 0.9, weight=0.0),
            FrameEvidence("f2", "ABC", 0.8, weight=0.0),
        ]
        r = fuse_candidates(evs)
        assert r.status == "accepted"


class TestFuseMultiframe:
    def test_dedup_then_fuse(self):
        img = make_img(100)
        results = [
            ("f1", "ABC123", 0.9, img),
            ("f2", "ABC123", 0.9, img),  # 重复内容
            ("f3", "ABC123", 0.8, make_img(200)),
        ]
        r = fuse_multiframe(results)
        assert r.unique_frame_count == 2
        assert r.status == "accepted"

    def test_same_content_two_frames_review(self):
        """同一内容图片换两个 frame_id：实际路径按内容去重为 1 帧 -> review。"""
        img = make_img(100)
        results = [
            ("f1", "ABC123", 0.9, img),
            ("f2", "ABC123", 0.9, img),  # 相同内容不同 frame_id
        ]
        r = fuse_multiframe(results)
        assert r.unique_frame_count == 1
        assert r.status == "review"


class TestFuseDualCode:
    def test_match(self):
        pkg = [("f1", "ABC123", 0.9, None), ("f2", "ABC123", 0.9, None)]
        body = [("f1", "ABC123", 0.9, None), ("f2", "ABC123", 0.9, None)]
        r = fuse_dual_code(pkg, body)
        assert r["decision"] == "match"

    def test_mismatch(self):
        pkg = [("f1", "ABC123", 0.9, None), ("f2", "ABC123", 0.9, None)]
        body = [("f1", "XYZ789", 0.9, None), ("f2", "XYZ789", 0.9, None)]
        r = fuse_dual_code(pkg, body)
        assert r["decision"] == "mismatch"

    def test_review_when_side_not_accepted(self):
        # 单帧两侧未达最小支持 -> review
        pkg = [("f1", "ABC123", 0.9, None)]
        body = [("f1", "ABC123", 0.9, None)]
        r = fuse_dual_code(pkg, body)
        assert r["decision"] == "review"

    def test_conflict_review(self):
        # 平票冲突 -> review
        pkg = [("f1", "ABC123", 0.9, None), ("f2", "WRONG", 0.9, None)]
        body = [("f1", "ABC123", 0.9, None), ("f2", "ABC123", 0.9, None)]
        r = fuse_dual_code(pkg, body)
        assert r["decision"] == "review"
