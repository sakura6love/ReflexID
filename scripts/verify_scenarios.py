"""基于真实识别结果展示评测判定（读取 results.csv，调用 evaluation 判定函数）。

不使用模拟识别结果；predicted 来自真实 OCR 输出的 results.csv。
"""

import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())

from backend.evaluation import (
    SNPolicy,
    evaluate_sn,
    evaluate_dual_code,
)


def main():
    results_csv = sys.argv[1]
    out_txt = Path(results_csv).with_name("verify_summary.txt")

    rows = list(csv.DictReader(open(results_csv, encoding="utf-8")))

    lines = []
    lines.append("逐条判定（真实识别结果）:")
    for r in rows:
        true = r["true_sn"]
        pred = r["predicted_sn"] or None
        status = r["status"]
        label = {
            "v1": "完全正确",
            "v2": "部分匹配",
            "v3": "空识别",
            "v4": "缺失图片",
            "v5": "双码-包装",
            "v6": "双码-机身",
        }.get(r["sample_id"], "")
        ev = evaluate_sn(true, pred)
        lines.append(
            f"  {r['sample_id']} [{label}] true={true!r} pred={pred!r} "
            f"status={status} is_exact={ev['is_exact']} eval_status={ev['status']}"
        )

    # 两码判定（p5 = v5 包装 + v6 机身）
    pkg = next(r for r in rows if r["sample_id"] == "v5")
    body = next(r for r in rows if r["sample_id"] == "v6")
    dual = evaluate_dual_code(
        pkg["true_sn"], body["true_sn"],
        pkg["predicted_sn"] or None, body["predicted_sn"] or None,
    )
    lines.append("")
    lines.append("双码判定 (pair_id=p5):")
    lines.append(f"  包装真值={pkg['true_sn']!r} 识别={pkg['predicted_sn']!r} is_exact={dual.packaging['is_exact']}")
    lines.append(f"  机身真值={body['true_sn']!r} 识别={body['predicted_sn']!r} is_exact={dual.body['is_exact']}")
    lines.append(f"  decision={dual.decision}  is_dual_success={dual.is_dual_success}")
    lines.append("  说明: 两侧识别值不同 -> decision=mismatch(两码不一致)；两侧各自整串正确 -> is_dual_success=True")

    text = "\n".join(lines)
    out_txt.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
