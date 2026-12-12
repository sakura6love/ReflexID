"""SN 标签前缀解析（仅剥离明确分隔的前缀）。

规则（与评测三分支共用同一实现）:
    - 只剥离位于字符串开头、且紧跟**明确分隔符**（冒号 / 点 / # / - / 空格）的
      SN / S/N / SERIAL / SERIAL NO / SERIAL NUMBER / SERIAL # 标签。
    - 保留原始 raw_text；不按真值截取；不替换易混淆字符（I/1/O/0/B/8 各自独立）。
    - 无明确分隔（如 "SNPFSILFR"）不剥离，避免误伤 SN 本体。
"""

from __future__ import annotations

import re

# 前缀: S/N | SN | SERIAL[ NO| NUMBER| #]  后必须跟分隔符（冒号类或至少一个空格）
_PREFIX_RE = re.compile(
    r"^\s*(?:S\s*/\s*N|SN|SERIAL(?:\s*(?:NO|NUMBER|#))?)(?:\s*[:\.#\-]\s*|\s+)",
    re.IGNORECASE,
)


def strip_label_prefix(text: str) -> tuple[str, bool]:
    """剥离明确分隔的 SN 标签前缀。

    返回 (处理后文本, 是否发生剥离)。若剥离后为空（整串只有前缀），不剥离。
    """
    if not isinstance(text, str) or not text:
        return text, False
    m = _PREFIX_RE.match(text)
    if not m:
        return text, False
    rest = text[m.end():]
    if not rest.strip():
        return text, False
    return rest.strip(), True
