"""标注工具链测试：几何换算、数据转换、导出检查、页面接口、EXIF。"""

from __future__ import annotations

import csv
import io

import numpy as np
import pytest

from backend.annotation_geometry import (
    box_from_drag,
    image_to_screen,
    screen_to_image,
    validate_box,
)
from backend.annotation_draft import WORK_FIELDS, build_draft
from backend.export_annotations import export
from backend.ocr_baseline import ANNOTATION_FIELDS

from tests.helpers import make_text_image, save_image


# ---------------------------------------------------------------------------
# 坐标几何
# ---------------------------------------------------------------------------


class TestGeometry:
    def test_screen_image_roundtrip(self):
        # 原图坐标 (120, 80) 在 scale=2, offset=(15,25) 下的屏幕坐标再转回
        sx, sy = image_to_screen(120, 80, 2.0, 15, 25)
        ix, iy = screen_to_image(sx, sy, 2.0, 15, 25)
        assert abs(ix - 120) < 1e-6 and abs(iy - 80) < 1e-6

    def test_screen_to_image_known(self):
        # scale=0.5, offset=(10,20): 屏幕(60,70) -> 原图 ((60-10)/.5,(70-20)/.5)=(100,100)
        ix, iy = screen_to_image(60, 70, 0.5, 10, 20)
        assert (ix, iy) == (100.0, 100.0)

    def test_invalid_scale(self):
        with pytest.raises(ValueError):
            screen_to_image(0, 0, 0, 0, 0)

    def test_box_from_drag_reverse(self):
        # 反向拖拽（右下->左上）也要得到正的 w/h
        x, y, w, h = box_from_drag(100, 80, 20, 10)
        assert (x, y, w, h) == (20, 10, 80, 70)

    def test_validate_box_ok(self):
        assert validate_box(10, 10, 50, 40, 200, 100) == []

    def test_validate_box_zero_size(self):
        assert validate_box(10, 10, 0, 40, 200, 100)

    def test_validate_box_negative(self):
        assert validate_box(-1, 10, 50, 40, 200, 100)

    def test_validate_box_out_of_bounds(self):
        assert validate_box(180, 10, 50, 40, 200, 100)

    def test_validate_box_non_int(self):
        assert validate_box(10.5, 10, 50, 40, 200, 100)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 数据转换
# ---------------------------------------------------------------------------


def _write_csv(path, fieldnames, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


class TestDraft:
    def test_dual_expands_two_and_shares_ids(self, tmp_path):
        ann = tmp_path / "annotations.csv"
        imp = tmp_path / "import_map.csv"
        _write_csv(ann, ["filename", "device_id", "true_sn", "photo_type",
                         "condition", "note"], [
            {"filename": "d1.jpg", "device_id": "device1", "true_sn": "SN1",
             "photo_type": "dual_code", "condition": "normal", "note": "x"},
        ])
        _write_csv(imp, ["original", "imported_as"], [
            {"original": "orig/d1.jpg", "imported_as": "d1.jpg"},
        ])
        out = tmp_path / "work.csv"
        s = build_draft(ann, imp, out, force=True)
        assert s["total_regions"] == 2
        rows = list(csv.DictReader(open(out, encoding="utf-8")))
        assert len(rows) == 2
        rts = {r["region_type"] for r in rows}
        assert rts == {"printed", "engraved"}
        # 两侧共享 frame/pair/base
        assert len({r["frame_id"] for r in rows}) == 1
        assert len({r["pair_id"] for r in rows}) == 1
        assert len({r["base_frame_id"] for r in rows}) == 1
        assert rows[0]["base_frame_id"] == rows[0]["frame_id"]
        # sample_id 唯一
        assert len({r["sample_id"] for r in rows}) == 2
        # true_sn 预填但待确认
        assert all(r["true_sn_status"] == "pending" for r in rows)
        assert all(r["task_type"] == "dual" for r in rows)
        assert all(r["split"] == "val" for r in rows)
        assert all(r["original_file"] == "orig/d1.jpg" for r in rows)

    def test_single_photos_one_each(self, tmp_path):
        ann = tmp_path / "a.csv"
        imp = tmp_path / "i.csv"
        _write_csv(ann, ["filename", "device_id", "true_sn", "photo_type",
                         "condition", "note"], [
            {"filename": "e1.jpg", "device_id": "device1", "true_sn": "SN1",
             "photo_type": "engraved_only", "condition": "normal", "note": ""},
            {"filename": "p1.jpg", "device_id": "device1", "true_sn": "SN1",
             "photo_type": "printed_only", "condition": "normal", "note": ""},
        ])
        _write_csv(imp, ["original", "imported_as"], [])
        out = tmp_path / "work.csv"
        s = build_draft(ann, imp, out, force=True)
        rows = list(csv.DictReader(open(out, encoding="utf-8")))
        assert s["total_regions"] == 2
        assert {r["region_type"] for r in rows} == {"engraved", "printed"}
        assert all(r["task_type"] == "single" for r in rows)
        # 不同原始照片不同 frame_id
        assert len({r["frame_id"] for r in rows}) == 2

    def test_real_dataset_counts(self):
        from pathlib import Path
        import csv

        ann = Path("dataset/annotations.csv")
        if not ann.exists():
            pytest.skip("无真实 annotations.csv")
        rows = list(csv.DictReader(open(ann, encoding="utf-8")))
        n_dual = sum(1 for r in rows if r["photo_type"] == "dual_code")
        n_single = sum(1 for r in rows if r["photo_type"] in ("engraved_only", "printed_only"))
        out = Path("dataset/_test_work_tmp.csv")
        try:
            s = build_draft(str(ann), "dataset/import_map.csv", out, force=True)
            assert s["total_regions"] == n_dual * 2 + n_single
            assert s["single_regions"] == n_single
            assert s["dual_regions"] == n_dual * 2
            assert s["dual_tasks"] == n_dual
        finally:
            out.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# 导出与检查
# ---------------------------------------------------------------------------


def _work_row(**kw):
    base = {k: "" for k in WORK_FIELDS}
    base.update({
        "device_id": "device1", "session_id": "unknown", "split": "val",
        "x": "0", "y": "0", "width": "0", "height": "0",
        "region_status": "pending", "true_sn_status": "pending",
        "task_type": "single", "source_photo_type": "engraved_only",
    })
    base.update(kw)
    return base


class TestExport:
    def _raw(self, tmp_path, names):
        raw = tmp_path / "raw"
        raw.mkdir()
        for n in names:
            save_image(make_text_image("SN", width=200, height=100), raw / n)
        return raw

    def test_all_pending_pilot_empty(self, tmp_path):
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="s1", filename="a.jpg", region_type="engraved"),
            _work_row(sample_id="s2", filename="b.jpg", region_type="engraved"),
        ])
        raw = self._raw(tmp_path, ["a.jpg", "b.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["status"] == "ok"
        assert rep["exported_regions"] == 0
        assert rep["pending_regions"] == 2
        assert rep["is_pilot"] is True
        assert (tmp_path / "v2_pilot.csv").exists()
        assert not (tmp_path / "v2.csv").exists()

    def test_confirmed_single_exported(self, tmp_path):
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="s1", filename="a.jpg", region_type="engraved",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="10", y="10", width="80", height="40"),
        ])
        raw = self._raw(tmp_path, ["a.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["exported_regions"] == 1
        rows = list(csv.DictReader(open(tmp_path / "v2.csv", encoding="utf-8")))
        assert list(rows[0].keys()) == ANNOTATION_FIELDS
        assert rows[0]["true_sn"] == "ABC123"
        assert rows[0]["x"] == "10"
        meta = list(csv.DictReader(open(tmp_path / "meta.csv", encoding="utf-8")))
        assert meta[0]["region_status"] == "confirmed"

    def test_half_dual_not_exported(self, tmp_path):
        # 双码仅确认一侧 -> 不导出该任务，计入 incomplete
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="d1_p", filename="d.jpg", region_type="printed",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="10", y="10", width="80", height="40"),
            _work_row(sample_id="d1_e", filename="d.jpg", region_type="engraved",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      region_status="pending", true_sn_status="pending"),
        ])
        raw = self._raw(tmp_path, ["d.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["exported_regions"] == 0
        assert rep["incomplete_dual_tasks"] == 1
        assert rep["is_pilot"] is True

    def test_half_dual_not_exported(self, tmp_path):  # noqa: F811 - 覆盖上一同名占位
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="d1_p", filename="d.jpg", region_type="printed",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="10", y="10", width="80", height="40"),
            _work_row(sample_id="d1_e", filename="d.jpg", region_type="engraved",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      region_status="pending", true_sn_status="pending"),
        ])
        raw = self._raw(tmp_path, ["d.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["exported_regions"] == 0
        assert rep["incomplete_dual_tasks"] == 1
        assert rep["is_pilot"] is True

    def test_full_dual_exported(self, tmp_path):
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="d1_p", filename="d.jpg", region_type="printed",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="10", y="10", width="80", height="40"),
            _work_row(sample_id="d1_e", filename="d.jpg", region_type="engraved",
                      task_type="dual", pair_id="p1", frame_id="f1", base_frame_id="f1",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="100", y="10", width="80", height="40"),
        ])
        raw = self._raw(tmp_path, ["d.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["exported_regions"] == 2
        assert rep["incomplete_dual_tasks"] == 0

    def test_invalid_coord_not_exported(self, tmp_path):
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="s1", filename="a.jpg", region_type="engraved",
                      true_sn="ABC123", region_status="confirmed",
                      true_sn_status="confirmed", x="10", y="10", width="9999", height="40"),
        ])
        raw = self._raw(tmp_path, ["a.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["exported_regions"] == 0
        assert rep["invalid_coord_regions"] == 1

    def test_duplicate_sample_id_structural_error(self, tmp_path):
        work = tmp_path / "work.csv"
        _write_csv(work, WORK_FIELDS, [
            _work_row(sample_id="dup", filename="a.jpg", region_type="engraved"),
            _work_row(sample_id="dup", filename="b.jpg", region_type="engraved"),
        ])
        raw = self._raw(tmp_path, ["a.jpg", "b.jpg"])
        rep = export(work, raw, tmp_path / "v2.csv", tmp_path / "meta.csv",
                     tmp_path / "rep.json")
        assert rep["status"] == "error"


# ---------------------------------------------------------------------------
# 页面接口
# ---------------------------------------------------------------------------


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    import backend.annotation_app as m

    raw = tmp_path / "raw"
    raw.mkdir()
    save_image(make_text_image("SN", width=200, height=100), raw / "a.jpg")
    work = tmp_path / "work.csv"
    _write_csv(work, WORK_FIELDS, [
        _work_row(sample_id="s1", filename="a.jpg", region_type="engraved",
                  true_sn="ABC123", task_type="single"),
    ])
    monkeypatch.setattr(m, "WORK_CSV", work)
    monkeypatch.setattr(m, "RAW_DIR", raw)
    from fastapi.testclient import TestClient
    return TestClient(m.app), work, raw


class TestAnnotationApp:
    def test_index(self, app_env):
        client, _, _ = app_env
        r = client.get("/")
        assert r.status_code == 200
        assert "ReflexID" in r.text

    def test_work_list(self, app_env):
        client, _, _ = app_env
        r = client.get("/api/work")
        assert r.status_code == 200
        data = r.json()
        assert data["summary"]["total_photos"] == 1
        assert data["photos"][0]["status"] == "pending"

    def test_image_returns_png(self, app_env):
        client, _, _ = app_env
        r = client.get("/api/image/a.jpg")
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/png"
        assert r.headers["X-Image-Width"] == "200"
        assert r.headers["X-Image-Height"] == "100"

    def test_crop_ok_and_invalid(self, app_env):
        client, _, _ = app_env
        ok = client.get("/api/crop/a.jpg?x=10&y=10&w=80&h=40")
        assert ok.status_code == 200
        bad = client.get("/api/crop/a.jpg?x=10&y=10&w=9999&h=40")
        assert bad.status_code == 400

    def test_save_valid_then_persist(self, app_env):
        client, work, _ = app_env
        payload = {"filename": "a.jpg", "regions": [{
            "sample_id": "s1", "x": 10, "y": 10, "width": 80, "height": 40,
            "true_sn": "ABC123", "true_sn_status": "confirmed",
            "region_status": "confirmed", "issue": "", "note": "ok",
        }]}
        r = client.post("/api/save", json=payload)
        assert r.status_code == 200
        rows = list(csv.DictReader(open(work, encoding="utf-8")))
        assert rows[0]["region_status"] == "confirmed"
        assert rows[0]["width"] == "80"
        assert rows[0]["true_sn"] == "ABC123"

    def test_save_invalid_box_rejected(self, app_env):
        client, _, _ = app_env
        payload = {"filename": "a.jpg", "regions": [{
            "sample_id": "s1", "x": 10, "y": 10, "width": 9999, "height": 40,
            "true_sn": "ABC123", "true_sn_status": "confirmed",
            "region_status": "confirmed", "issue": "", "note": "",
        }]}
        r = client.post("/api/save", json=payload)
        assert r.status_code == 400

    def test_save_unknown_sample_rejected(self, app_env):
        client, _, _ = app_env
        payload = {"filename": "a.jpg", "regions": [{
            "sample_id": "nope", "x": 0, "y": 0, "width": 10, "height": 10,
            "true_sn": "", "true_sn_status": "pending",
            "region_status": "pending", "issue": "", "note": "",
        }]}
        r = client.post("/api/save", json=payload)
        assert r.status_code == 400

    def test_exif_orientation_applied(self, tmp_path, monkeypatch):
        import backend.annotation_app as m
        from PIL import Image

        raw = tmp_path / "raw"
        raw.mkdir()
        img = Image.new("RGB", (200, 100), (128, 128, 128))
        exif = img.getexif()
        exif[0x0112] = 6
        img.save(str(raw / "rot.jpg"), exif=exif)
        monkeypatch.setattr(m, "RAW_DIR", raw)
        from fastapi.testclient import TestClient
        client = TestClient(m.app)
        r = client.get("/api/image/rot.jpg")
        assert r.status_code == 200
        # EXIF 6 -> 旋转90 -> 原 200x100 变 100x200
        assert r.headers["X-Image-Width"] == "100"
        assert r.headers["X-Image-Height"] == "200"
