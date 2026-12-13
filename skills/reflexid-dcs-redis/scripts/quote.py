#!/usr/bin/env python3
"""DCS 报价单模板。取不到真实单价即「待控制台确认」，禁止估算/虚构数值。"""

from __future__ import annotations

import argparse
import json


def main() -> None:
    ap = argparse.ArgumentParser(description="DCS 报价单模板（未取真实单价不填数值）")
    ap.add_argument("--region", default="待控制台确认")
    ap.add_argument("--spec", default="单机·基础版·最小内存（以控制台可购为准）")
    ap.add_argument("--hourly_price", type=float, default=None,
                    help="仅当从控制台/价格计算器取得真实单价时传入；否则留空")
    ap.add_argument("--vpc_id", default="待控制台确认")
    ap.add_argument("--subnet_id", default="待控制台确认")
    ap.add_argument("--security_group", default="待控制台确认")
    args = ap.parse_args()

    if args.hourly_price is None:
        price_source = "待控制台确认"
        hourly = None
        cost_24h = None
        cost_48h = None
    else:
        price_source = "控制台/价格计算器（用户确认）"
        hourly = args.hourly_price
        cost_24h = round(hourly * 24, 2)
        cost_48h = round(hourly * 48, 2)

    quote = {
        "region": args.region, "vpc_id": args.vpc_id, "subnet_id": args.subnet_id,
        "security_group": args.security_group, "spec": args.spec, "billing_mode": "按需(ondemand)",
        "price_source": price_source,
        "price_captured_at": None,
        "hourly_price": hourly,
        "cost_24h": cost_24h,
        "cost_48h": cost_48h,
        "cost_formula": "24h=hourly_price×24; 48h=hourly_price×48（推算）",
        "voucher_note": "代金券 50 元待核实适用范围（费用中心）",
        "purchase_status": "未购买",
        "note": "未取得真实单价时不填任何数值；价格以华为云价格计算器 https://www.huaweicloud.com/pricing/calculator.html 为准，禁止虚构。",
    }
    print(json.dumps(quote, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
