"""基线评测数据流测试。"""

from __future__ import annotations

import csv
import os
from pathlib import Path

import pytest

from backend.evaluation import SNPolicy
from backend.ocr_baseline import (
    run_baseline,
    validate_annotations,
    ANNOTATION_FIELDS,
)
from backend.sn_extractor import SNExtractionResult

from tests.helpers import make_text_image, save_image, make_corrupt_image


def write_annotations(path: Path, rows: list[dict]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=ANNOTATION_FIELDS)
        writer.writeheader()
        for row in rows:
            full = {k: "" for k in ANNOTATION_FIELDS}
            full.update(row)
            writer.writerow(full)


def base_row(**kwargs) -> dict:
    row = {
        "sample_id": "s1",
        "device_id": "d1",
        "session_id": "sess1",
        "pair_id": "p1",
        "frame_id": "f1",
        "filename": "test.jpg",
        "region_type": "printed",
        "true_sn": "ABC123",
        "condition": "normal",
        "split": "test",
        "x": "",
        "y": "",
        "width": "",
        "height": "",
    }
    row.update(kwargs)
    return row


class TestValidateAnnotations:
    def test_valid(self):
        rows = [base_row()]
        errors = validate_annotations(rows)
        assert errors == []

    def test_empty_true_sn(self):
        rows = [base_row(true_sn="")]
        errors = validate_annotations(rows)
        assert any(e.field == "true_sn" for e in errors)

    def test_invalid_region_type(self):
        rows = [base_row(region_type="barcode")]
        errors = validate_annotations(rows)
        assert any(e.field == "region_type" for e in errors)

    def test_invalid_coords(self):
        rows = [base_row(x="0", y="0", width="-5", height="10")]
        errors = validate_annotations(rows)
        assert any(e.field == "width" for e in errors)

    def test_duplicate_sample_id(self):
        rows = [base_row(sample_id="s1"), base_row(sample_id="s1")]
        errors = validate_annotations(rows)
        assert any("重复" in e.message for e in errors)

    def test_cross_split_leak(self):
        rows = [
            base_row(sample_id="s1", device_id="d1", split="train"),
            base_row(sample_id="s2", device_id="d1", split="test"),
        ]
        errors = validate_annotations(rows)
        assert any("泄漏" in e.message for e in errors)

    def test_pair_truth_conflict(self):
        """同一 pair 同一侧真值不一致 -> 报冲突，避免被最后一行覆盖。"""
        rows = [
            base_row(sample_id="s1", pair_id="p", region_type="printed", true_sn="ABC123"),
            base_row(sample_id="s2", pair_id="p", region_type="printed", true_sn="XYZ789"),
        ]
        errors = validate_annotations(rows)
        assert any("冲突" in e.message for e in errors)

    def test_pair_cross_device(self):
        """同一 pair 归属多个设备 -> 报混组。"""
        rows = [
            base_row(sample_id="s1", pair_id="p", region_type="printed",
                     device_id="d1", true_sn="ABC123"),
            base_row(sample_id="s2", pair_id="p", region_type="engraved",
                     device_id="d2", true_sn="ABC123"),
        ]
        errors = validate_annotations(rows)
        assert any("多个设备" in e.message for e in errors)

    def test_dual_requires_pair_id(self):
        """task_type=dual 但 pair_id 为空 -> 报错（否则会被静默排除、遗漏分母）。"""
        rows = [base_row(sample_id="s1", task_type="dual", pair_id="")]
        errors = validate_annotations(rows)
        assert any("pair_id 为空" in e.message for e in errors)

    def test_task_type_consistency(self):
        """同一任务 task_type 不一致 -> 报错。"""
        rows = [
            base_row(sample_id="s1", pair_id="p", region_type="printed", task_type="dual"),
            base_row(sample_id="s2", pair_id="p", region_type="engraved", task_type="single"),
        ]
        errors = validate_annotations(rows)
        assert any("task_type 不一致" in e.message for e in errors)


class TestRunBaseline:
    def test_empty_dataset_raises(self, tmp_path):
        ann = tmp_path / "ann.csv"
        ann.write_text(",".join(ANNOTATION_FIELDS) + "\n", encoding="utf-8")
        with pytest.raises(ValueError, match="数据集为空"):
            run_baseline(ann, tmp_path, tmp_path / "out.csv")

    def test_annotation_error_reported(self, tmp_path):
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [base_row(true_sn="")])
        summary = run_baseline(ann, tmp_path, tmp_path / "out.csv")
        assert summary["status"] == "annotation_error"

    def test_missing_image_kept_in_results(self, tmp_path):
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [base_row(filename="nonexistent.jpg")])
        summary = run_baseline(
            ann, tmp_path, tmp_path / "out.csv", predict_fn=None
        )
        assert summary["status"] == "ok"
        assert summary["missing_images"] == 1
        assert summary["run_errors"] == 1
        assert summary["accuracy"] == 0.0

    def test_valid_with_mock_predict(self, tmp_path):
        img_path = save_image(
            make_text_image("ABC123"), tmp_path / "raw" / "test.jpg"
        )
        ann = tmp_path / "ann.csv"
        write_annotations(
            ann, [base_row(filename="test.jpg", true_sn="ABC123")]
        )

        def mock_predict(image_path, region):
            return SNExtractionResult(
                predicted_sn="ABC123", status="ok", raw_texts=["ABC123"]
            )

        summary = run_baseline(
            ann,
            tmp_path / "raw",
            tmp_path / "out.csv",
            predict_fn=mock_predict,
        )
        assert summary["exact_count"] == 1
        assert summary["accuracy"] == 1.0
        assert summary["run_errors"] == 0

    def test_wrong_prediction_fails(self, tmp_path):
        save_image(make_text_image("ABC123"), tmp_path / "raw" / "test.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [base_row(true_sn="ABC123")])

        def mock_predict(image_path, region):
            return SNExtractionResult(
                predicted_sn="XABC123Y", status="ok", raw_texts=["XABC123Y"]
            )

        summary = run_baseline(
            ann, tmp_path / "raw", tmp_path / "out.csv", predict_fn=mock_predict
        )
        assert summary["exact_count"] == 0
        assert summary["accuracy"] == 0.0

    def test_result_fields_fixed(self, tmp_path):
        save_image(make_text_image("ABC"), tmp_path / "raw" / "t.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [base_row(filename="t.jpg")])
        out = tmp_path / "out.csv"
        run_baseline(ann, tmp_path / "raw", out, predict_fn=None)
        with open(out, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            from backend.ocr_baseline import RESULT_FIELDS
            assert reader.fieldnames == RESULT_FIELDS

    def test_dual_code_stats(self, tmp_path):
        """双码按任务计算：需 task_type=dual 才纳入；两侧识别都对才算识别成功。"""
        save_image(make_text_image(), tmp_path / "raw" / "pkg.jpg")
        save_image(make_text_image(), tmp_path / "raw" / "body.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="pkg.jpg", region_type="printed",
                     true_sn="ABC123", pair_id="p1", task_type="dual"),
            base_row(sample_id="s2", filename="body.jpg", region_type="engraved",
                     true_sn="ABC123", pair_id="p1", task_type="dual"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(
                predicted_sn="ABC123", status="ok", raw_texts=["ABC123"]
            )

        summary = run_baseline(
            ann, tmp_path / "raw", tmp_path / "out.csv", predict_fn=mock_predict
        )
        assert summary["dual_code"]["dual_total"] == 1
        assert summary["dual_code"]["recognition_success"] == 1

    def test_dual_code_only_one_correct(self, tmp_path):
        save_image(make_text_image(), tmp_path / "raw" / "pkg.jpg")
        save_image(make_text_image(), tmp_path / "raw" / "body.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="pkg.jpg", region_type="printed",
                     true_sn="ABC123", pair_id="p1", task_type="dual"),
            base_row(sample_id="s2", filename="body.jpg", region_type="engraved",
                     true_sn="ABC123", pair_id="p1", task_type="dual"),
        ])

        def mock_predict(image_path, region):
            sn = "ABC123" if "pkg" in image_path else "WRONG"
            return SNExtractionResult(
                predicted_sn=sn, status="ok", raw_texts=[sn]
            )

        summary = run_baseline(
            ann, tmp_path / "raw", tmp_path / "out.csv", predict_fn=mock_predict
        )
        assert summary["dual_code"]["recognition_success"] == 0

    def test_output_dir_created(self, tmp_path):
        save_image(make_text_image(), tmp_path / "raw" / "t.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [base_row(filename="t.jpg")])
        out = tmp_path / "deep" / "nested" / "out.csv"
        run_baseline(ann, tmp_path / "raw", out, predict_fn=None)
        assert out.exists()

    def test_chinese_path(self, tmp_path):
        """中文路径行为正确。"""
        raw_dir = tmp_path / "原始图片"
        save_image(make_text_image("ABC123"), raw_dir / "测试.jpg")
        ann = tmp_path / "标注.csv"
        write_annotations(ann, [base_row(filename="测试.jpg")])
        out = tmp_path / "结果" / "输出.csv"
        summary = run_baseline(ann, raw_dir, out, predict_fn=None)
        assert summary["status"] == "ok"
        assert out.exists()


class TestCerSumsAllRows:
    def test_cer_equals_sum_of_rows(self, tmp_path):
        """汇总编辑距离必须等于各行 edit_distance 之和，含缺失/异常/空预测。"""
        raw = tmp_path / "raw"
        raw.mkdir()
        for name in ("v1.png", "v2.png", "v3.png", "v5.png", "v6.png"):
            save_image(make_text_image("X"), raw / name)
        # v4 图片缺失
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="v1", filename="v1.png", true_sn="ABC123", pair_id=""),
            base_row(sample_id="v2", filename="v2.png", true_sn="ABC1234", pair_id=""),
            base_row(sample_id="v3", filename="v3.png", true_sn="ABC999", pair_id=""),
            base_row(sample_id="v4", filename="v4_missing.png", true_sn="ABC777", pair_id=""),
            base_row(
                sample_id="v5", filename="v5.png", true_sn="ABC123",
                pair_id="p5", region_type="printed", frame_id="f5",
            ),
            base_row(
                sample_id="v6", filename="v6.png", true_sn="XYZ789",
                pair_id="p5", region_type="engraved", frame_id="f6",
            ),
        ])
        mapping = {
            "v1.png": "ABC123", "v2.png": "ABC123", "v3.png": "",
            "v5.png": "ABC123", "v6.png": "XYZ789",
        }

        def mock_predict(image_path, region):
            pred = mapping.get(os.path.basename(image_path), "")
            return SNExtractionResult(
                predicted_sn=pred,
                status="ok" if pred else "empty",
                raw_texts=[pred] if pred else [],
            )

        out = tmp_path / "out.csv"
        summary = run_baseline(ann, raw, out, predict_fn=mock_predict)
        with open(out, encoding="utf-8") as f:
            out_rows = list(csv.DictReader(f))
        sum_ed = sum(int(r["edit_distance"]) for r in out_rows)
        # v1:0, v2:1, v3:6, v4:6（缺失图片）, v5:0, v6:0 -> 13
        assert summary["cer_total_edit"] == sum_ed == 13
        assert summary["cer_total_true_chars"] == 37
        assert abs(summary["cer_overall"] - 13 / 37) < 1e-9


class TestDualCodeNoTruthPicking:
    def test_cross_frame_cannot_succeed(self, tmp_path):
        """帧1包装对/机身错、帧2包装错/机身对：多帧融合冲突，双码不算成功。"""
        raw = tmp_path / "raw"
        raw.mkdir()
        for name in ("f1p.png", "f1b.png", "f2p.png", "f2b.png"):
            save_image(make_text_image("X"), raw / name)
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="f1p.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frame1", task_type="dual"),
            base_row(sample_id="s2", filename="f1b.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frame1", task_type="dual"),
            base_row(sample_id="s3", filename="f2p.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frame2", task_type="dual"),
            base_row(sample_id="s4", filename="f2b.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frame2", task_type="dual"),
        ])
        mapping = {
            "f1p.png": "ABC123", "f1b.png": "WRONG1",
            "f2p.png": "WRONG2", "f2b.png": "ABC123",
        }

        def mock_predict(image_path, region):
            pred = mapping[os.path.basename(image_path)]
            return SNExtractionResult(predicted_sn=pred, status="ok", raw_texts=[pred])

        summary = run_baseline(
            ann, raw, tmp_path / "out.csv",
            predict_fn=mock_predict, dual_mode="multi_frame",
        )
        assert summary["dual_code"]["dual_total"] == 1
        assert summary["dual_code"]["recognition_success"] == 0
        # 多帧融合冲突 -> 核验绝不为 match
        assert summary["dual_code"]["verification_decisions"]["match"] == 0


class TestDualTaskSelection:
    def test_no_task_type_excluded(self, tmp_path):
        """未标记 task_type 的 pair 不纳入双码统计（不凭 pair_id 决定）。"""
        save_image(make_text_image(), tmp_path / "raw" / "p.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="p.jpg", region_type="printed",
                     true_sn="ABC123", pair_id="p1"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        summary = run_baseline(
            ann, tmp_path / "raw", tmp_path / "out.csv", predict_fn=mock_predict
        )
        assert summary["dual_code"]["dual_total"] == 0

    def test_single_task_excluded(self, tmp_path):
        save_image(make_text_image(), tmp_path / "raw" / "p.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="p.jpg", region_type="printed",
                     true_sn="ABC123", pair_id="p1", task_type="single"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        summary = run_baseline(
            ann, tmp_path / "raw", tmp_path / "out.csv", predict_fn=mock_predict
        )
        assert summary["dual_code"]["dual_total"] == 0


class TestSingleVsMultiFrameMode:
    def _setup(self, tmp_path):
        raw = tmp_path / "raw"
        raw.mkdir()
        save_image(make_text_image("X"), raw / "pkg.png")
        save_image(make_text_image("X"), raw / "body.png")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="pkg.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="f1", task_type="dual"),
            base_row(sample_id="s2", filename="body.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="f1", task_type="dual"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        return raw, ann, mock_predict

    def test_single_frame_counts_recognition_but_review(self, tmp_path):
        raw, ann, mock_predict = self._setup(tmp_path)
        summary = run_baseline(
            ann, raw, tmp_path / "out.csv",
            predict_fn=mock_predict, dual_mode="single_frame",
        )
        # 单帧可统计识别准确率
        assert summary["dual_code"]["recognition_success"] == 1
        # 但核验决策复用实际决策函数：单帧未达 min_support -> review，绝不 match
        assert summary["dual_code"]["verification_decisions"]["match"] == 0
        assert summary["dual_code"]["verification_decisions"]["review"] == 1

    def test_multi_frame_single_frame_data_review(self, tmp_path):
        raw, ann, mock_predict = self._setup(tmp_path)
        summary = run_baseline(
            ann, raw, tmp_path / "out.csv",
            predict_fn=mock_predict, dual_mode="multi_frame",
        )
        # 多帧核验下单帧证据不 accepted -> 识别不算成功、核验 review
        assert summary["dual_code"]["recognition_success"] == 0
        assert summary["dual_code"]["verification_decisions"]["review"] == 1


class TestSameContentDifferentFrameId:
    def test_eval_and_fuse_both_review(self, tmp_path):
        """同一内容图片换两个 frame_id：评测经内容去重后单帧 -> 核验 review。"""
        raw = tmp_path / "raw"
        raw.mkdir()
        img = make_text_image("ABC123")
        save_image(img, raw / "pkg1.png")
        save_image(img.copy(), raw / "pkg2.png")  # 内容完全相同
        save_image(img.copy(), raw / "body1.png")
        save_image(img.copy(), raw / "body2.png")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="pkg1.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frameA", task_type="dual"),
            base_row(sample_id="s2", filename="pkg2.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frameB", task_type="dual"),
            base_row(sample_id="s3", filename="body1.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frameA", task_type="dual"),
            base_row(sample_id="s4", filename="body2.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frameB", task_type="dual"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        summary = run_baseline(
            ann, raw, tmp_path / "out.csv",
            predict_fn=mock_predict, dual_mode="multi_frame",
        )
        # 每侧两张同内容不同 frame_id -> 内容去重为 1 帧 -> 不达 min_support -> review
        assert summary["dual_code"]["verification_decisions"]["review"] == 1
        assert summary["dual_code"]["verification_decisions"]["match"] == 0


class TestSingleFrameBaseFrameId:
    def _rows(self, **base):
        return [
            base_row(sample_id="s1", filename="f1p.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frame1",
                     task_type="dual", **base),
            base_row(sample_id="s2", filename="f1b.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frame1",
                     task_type="dual", **base),
            base_row(sample_id="s3", filename="f2p.png", region_type="printed",
                     true_sn="ABC123", pair_id="p", frame_id="frame2",
                     task_type="dual", **base),
            base_row(sample_id="s4", filename="f2b.png", region_type="engraved",
                     true_sn="ABC123", pair_id="p", frame_id="frame2",
                     task_type="dual", **base),
        ]

    def _raw(self, tmp_path):
        raw = tmp_path / "raw"
        raw.mkdir()
        for n in ("f1p.png", "f1b.png", "f2p.png", "f2b.png"):
            save_image(make_text_image("X"), raw / n)
        return raw

    def test_empty_prediction_not_replaced_by_other_frame(self, tmp_path):
        """帧1包装对/机身空、帧2包装空/机身对；base=帧1 -> 单帧双码成功必须 False。"""
        raw = self._raw(tmp_path)
        ann = tmp_path / "ann.csv"
        write_annotations(ann, self._rows(base_frame_id="frame1"))
        mapping = {"f1p.png": "ABC123", "f1b.png": "", "f2p.png": "", "f2b.png": "ABC123"}

        def mock_predict(image_path, region):
            pred = mapping[os.path.basename(image_path)]
            return SNExtractionResult(
                predicted_sn=pred,
                status="ok" if pred else "empty",
                raw_texts=[pred] if pred else [],
            )

        summary = run_baseline(
            ann, raw, tmp_path / "out.csv",
            predict_fn=mock_predict, dual_mode="single_frame",
        )
        # 基准帧 frame1 机身预测为空，绝不换帧到 frame2 -> 识别不成功
        assert summary["dual_code"]["recognition_success"] == 0
        assert summary["dual_code"]["verification_decisions"]["match"] == 0

    def test_multi_frame_without_base_raises(self, tmp_path):
        """单帧模式下多帧且未指定 base_frame_id -> 报错。"""
        raw = self._raw(tmp_path)
        ann = tmp_path / "ann.csv"
        write_annotations(ann, self._rows())

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        with pytest.raises(ValueError, match="单帧模式"):
            run_baseline(
                ann, raw, tmp_path / "out.csv",
                predict_fn=mock_predict, dual_mode="single_frame",
            )


class TestResultFieldsTaskType:
    def test_task_type_in_result_fields(self):
        from backend.ocr_baseline import RESULT_FIELDS

        assert "task_type" in RESULT_FIELDS

    def test_task_type_written_to_csv(self, tmp_path):
        save_image(make_text_image(), tmp_path / "raw" / "p.jpg")
        ann = tmp_path / "ann.csv"
        write_annotations(ann, [
            base_row(sample_id="s1", filename="p.jpg", pair_id="p1",
                     task_type="dual"),
            base_row(sample_id="s2", filename="p.jpg", pair_id="p1",
                     region_type="engraved", task_type="dual"),
        ])

        def mock_predict(image_path, region):
            return SNExtractionResult(predicted_sn="ABC123", status="ok", raw_texts=["ABC123"])

        out = tmp_path / "out.csv"
        run_baseline(ann, tmp_path / "raw", out, predict_fn=mock_predict)
        with open(out, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            assert "task_type" in (reader.fieldnames or [])
            values = {r["task_type"] for r in reader}
            assert values == {"dual"}
