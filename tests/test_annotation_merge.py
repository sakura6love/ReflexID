"""增量合并测试：保留人工字段、新增、总数、幂等、冲突复核。"""

from __future__ import annotations

import csv

from backend.annotation_merge import merge, WORK_FIELDS

from tests.helpers import make_text_image, save_image


def _write_csv(path, fields, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _wrow(**kw):
    base = {k: "" for k in WORK_FIELDS}
    base.update({
        "device_id": "device1", "session_id": "unknown", "split": "val",
        "x": "0", "y": "0", "width": "0", "height": "0",
        "region_status": "pending", "true_sn_status": "pending",
        "task_type": "single", "source_photo_type": "engraved_only",
    })
    base.update(kw)
    return base


class TestMerge:
    def _setup(self, tmp_path):
        raw = tmp_path / "raw"
        raw.mkdir()
        for n in ("a.jpg", "b.jpg", "c.jpg"):
            save_image(make_text_image("SN", width=200, height=100), raw / n)
        ann = tmp_path / "ann.csv"
        _write_csv(ann, ["filename", "device_id", "true_sn", "photo_type", "condition", "note"], [
            {"filename": "a.jpg", "device_id": "device1", "true_sn": "SN1",
             "photo_type": "engraved_only", "condition": "normal", "note": ""},
            {"filename": "b.jpg", "device_id": "device2", "true_sn": "SN2",
             "photo_type": "printed_only", "condition": "normal", "note": ""},
            {"filename": "c.jpg", "device_id": "device1", "true_sn": "SN1",
             "photo_type": "dual_code", "condition": "normal", "note": ""},
        ])
        imp = tmp_path / "imp.csv"
        _write_csv(imp, ["original", "imported_as"], [])
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _wrow(sample_id="a_eng", filename="a.jpg", region_type="engraved",
                  device_id="device1", x="10", y="10", width="80", height="40",
                  true_sn="SN1", region_status="confirmed", true_sn_status="confirmed"),
            _wrow(sample_id="c_prt", filename="c.jpg", region_type="printed",
                  device_id="device1", task_type="dual", pair_id="p_c",
                  frame_id="f_c", base_frame_id="f_c"),
            _wrow(sample_id="c_eng", filename="c.jpg", region_type="engraved",
                  device_id="device1", task_type="dual", pair_id="p_c",
                  frame_id="f_c", base_frame_id="f_c", region_status="confirmed",
                  true_sn_status="unreadable", x="5", y="5", width="20", height="20"),
        ])
        return work, ann, imp, raw

    def test_preserves_human_and_adds(self, tmp_path):
        work, ann, imp, raw = self._setup(tmp_path)
        rep = merge(str(work), str(ann), str(imp), str(raw),
                    str(tmp_path / "rep.json"), old_commit="nonexistent")
        assert rep["status"] == "ok"
        assert rep["old_records"] == 3
        assert rep["added_records"] == 1  # b_prt
        assert rep["total_records"] == 4
        assert rep["expected_total"] == 4
        rows = list(csv.DictReader(open(work, encoding="utf-8")))
        a = next(r for r in rows if r["sample_id"] == "a_eng")
        assert a["x"] == "10" and a["true_sn"] == "SN1" and a["region_status"] == "confirmed"
        ce = next(r for r in rows if r["sample_id"] == "c_eng")
        assert ce["true_sn_status"] == "unreadable" and ce["x"] == "5"
        b = next(r for r in rows if r["filename"] == "b.jpg")
        assert b["true_sn_status"] == "pending" and b["region_status"] == "pending"
        # 人工修改记录：a_eng + c_eng
        assert rep["human_modified_records"] == 2

    def test_idempotent(self, tmp_path):
        work, ann, imp, raw = self._setup(tmp_path)
        merge(str(work), str(ann), str(imp), str(raw),
              str(tmp_path / "r1.json"), old_commit="nonexistent")
        rep2 = merge(str(work), str(ann), str(imp), str(raw),
                     str(tmp_path / "r2.json"), old_commit="nonexistent")
        assert rep2["added_records"] == 0
        assert rep2["total_records"] == 4

    def test_device_mismatch_marks_recheck(self, tmp_path):
        work, ann, imp, raw = self._setup(tmp_path)
        rows = list(csv.DictReader(open(work, encoding="utf-8")))
        for r in rows:
            if r["sample_id"] == "a_eng":
                r["device_id"] = "olddev"
        _write_csv(work, WORK_FIELDS, rows)
        rep = merge(str(work), str(ann), str(imp), str(raw),
                    str(tmp_path / "rep.json"), old_commit="nonexistent")
        assert rep["conflict_count"] >= 1
        assert any(c["type"] == "device_mismatch" for c in rep["conflicts"])
        rows2 = list(csv.DictReader(open(work, encoding="utf-8")))
        a = next(r for r in rows2 if r["sample_id"] == "a_eng")
        assert "needs_recheck" in a["issue"]
        assert a["x"] == "10"  # 原坐标保留（不当作有效，但值不丢）
