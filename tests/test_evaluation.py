"""SN 判定与评测核心测试。"""

from __future__ import annotations

import pytest

from backend.evaluation import (
    SNPolicy,
    normalize_sn,
    evaluate_sn,
    edit_distance,
    char_error_rate,
    evaluate_dual_code,
)


class TestNormalizeSN:
    def test_default_only_strips(self):
        assert normalize_sn("  ABC123  ", SNPolicy()) == "ABC123"

    def test_case_insensitive(self):
        policy = SNPolicy(case_sensitive=False)
        assert normalize_sn("abc123", policy) == "ABC123"

    def test_remove_internal_spaces(self):
        policy = SNPolicy(remove_internal_spaces=True)
        assert normalize_sn("AB C 123", policy) == "ABC123"

    def test_remove_hyphens(self):
        policy = SNPolicy(remove_hyphens=True)
        assert normalize_sn("AB-123", policy) == "AB123"

    def test_combined(self):
        policy = SNPolicy(
            case_sensitive=False,
            remove_internal_spaces=True,
            remove_hyphens=True,
        )
        assert normalize_sn(" ab - C 123 ", policy) == "ABC123"

    def test_type_error(self):
        with pytest.raises(TypeError):
            normalize_sn(123, SNPolicy())  # type: ignore[arg-type]


class TestEvaluateSN:
    def test_exact_match_success(self):
        r = evaluate_sn("ABC123", "ABC123")
        assert r["is_success"] is True
        assert r["is_exact"] is True
        assert r["status"] == "ok"

    def test_empty_prediction_fails(self):
        r = evaluate_sn("ABC123", "")
        assert r["is_success"] is False
        assert r["status"] == "no_prediction"

    def test_none_prediction_fails(self):
        r = evaluate_sn("ABC123", None)
        assert r["is_success"] is False
        assert r["status"] == "no_prediction"

    def test_partial_fails(self):
        r = evaluate_sn("ABC123", "ABC")
        assert r["is_success"] is False

    def test_superset_fails(self):
        r = evaluate_sn("ABC123", "XABC123Y")
        assert r["is_success"] is False

    def test_empty_ground_truth_raises(self):
        with pytest.raises(ValueError):
            evaluate_sn("", "ABC123")
        with pytest.raises(ValueError):
            evaluate_sn("   ", "ABC123")

    def test_O_vs_0_fails(self):
        r = evaluate_sn("ABO123", "AB0123")
        assert r["is_success"] is False

    def test_hyphen_default_fails(self):
        r = evaluate_sn("AB-123", "AB123")
        assert r["is_success"] is False

    def test_hyphen_with_policy(self):
        policy = SNPolicy(remove_hyphens=True)
        r = evaluate_sn("AB-123", "AB123", policy)
        assert r["is_success"] is True

    def test_I_vs_1_fails(self):
        r = evaluate_sn("C8I75A", "C8175A")
        assert r["is_success"] is False


class TestEditDistance:
    def test_identical(self):
        assert edit_distance("ABC", "ABC") == 0

    def test_empty_a(self):
        assert edit_distance("", "ABC") == 3

    def test_empty_b(self):
        assert edit_distance("ABC", "") == 3

    def test_one_substitution(self):
        assert edit_distance("ABC", "AXC") == 1

    def test_insertion(self):
        assert edit_distance("AB", "ABC") == 1

    def test_deletion(self):
        assert edit_distance("ABC", "AB") == 1


class TestCER:
    def test_perfect(self):
        r = char_error_rate("ABC123", "ABC123")
        assert r["cer"] == 0.0

    def test_no_prediction(self):
        r = char_error_rate("ABC123", None)
        assert r["cer"] == 1.0

    def test_one_error(self):
        r = char_error_rate("ABC123", "AXC123")
        assert r["edit_distance"] == 1
        assert r["cer"] == pytest.approx(1 / 6)


class TestDualCode:
    def test_both_correct(self):
        r = evaluate_dual_code("ABC123", "ABC123", "ABC123", "ABC123")
        assert r.is_dual_success is True
        assert r.decision == "match"

    def test_only_packaging_correct(self):
        r = evaluate_dual_code("ABC123", "XYZ789", "ABC123", "WRONG")
        assert r.is_dual_success is False

    def test_only_body_correct(self):
        r = evaluate_dual_code("ABC123", "XYZ789", "WRONG", "XYZ789")
        assert r.is_dual_success is False

    def test_both_missing_review(self):
        r = evaluate_dual_code("ABC123", "XYZ789", None, None)
        assert r.decision == "review"
        assert r.is_dual_success is False

    def test_one_missing_review(self):
        r = evaluate_dual_code("ABC123", "XYZ789", "ABC123", None)
        assert r.decision == "review"

    def test_both_present_mismatch(self):
        r = evaluate_dual_code("ABC123", "XYZ789", "ABC123", "DIFFERENT")
        assert r.decision == "mismatch"

    def test_both_present_match_but_wrong(self):
        """两侧预测一致但都错：decision=match 但 is_dual_success=False。"""
        r = evaluate_dual_code("ABC123", "XYZ789", "WRONG", "WRONG")
        assert r.decision == "match"
        assert r.is_dual_success is False
