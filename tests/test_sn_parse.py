"""SN 前缀解析测试。"""

from __future__ import annotations

import pytest

from backend.sn_parse import strip_label_prefix


class TestStripLabelPrefix:
    @pytest.mark.parametrize("raw,expected", [
        ("SN:PF5VLFT4", "PF5VLFT4"),
        ("SN PFSTLFTA", "PFSTLFTA"),
        ("S/N:ABC123", "ABC123"),
        ("S/N ABC123", "ABC123"),
        ("SERIAL NO: XYZ", "XYZ"),
        ("SERIAL NUMBER:XYZ", "XYZ"),
        ("SERIAL#:XYZ", "XYZ"),
        ("sn:abc", "abc"),
        ("  SN :  PF5VLFT4", "PF5VLFT4"),
    ])
    def test_strip_clear_separated(self, raw, expected):
        out, removed = strip_label_prefix(raw)
        assert out == expected
        assert removed is True

    @pytest.mark.parametrize("raw", [
        "SNPFSILFR",   # 无分隔，不剥离
        "PF5VLFT4",
        "SN:",         # 整串只有前缀，不剥离
        "",
    ])
    def test_no_strip(self, raw):
        out, removed = strip_label_prefix(raw)
        assert out == raw
        assert removed is False

    def test_no_confusable_char_substitution(self):
        # 不替换易混淆字符：0 仍是 0，不变成 O
        out, _ = strip_label_prefix("SN:AB0123")
        assert out == "AB0123"

    def test_no_truth_truncation(self):
        # 不按真值截取：剥前缀后保留其余全部字符
        out, _ = strip_label_prefix("SN:PF5VLFT4XYZ")
        assert out == "PF5VLFT4XYZ"

    def test_non_str(self):
        out, removed = strip_label_prefix(None)  # type: ignore[arg-type]
        assert out is None and removed is False
