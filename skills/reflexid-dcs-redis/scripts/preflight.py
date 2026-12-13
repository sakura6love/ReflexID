#!/usr/bin/env python3
"""DCS Redis 创建前预演：参数/权限/校验项与「同区域同 VPC 最低按需」方案方向。

默认只读预演，不创建、不下单。真实创建需用户确认与授权（见 create_dcs.py --apply）。
"""

from __future__ import annotations

import argparse
import json


def main() -> None:
    ap = argparse.ArgumentParser(description="DCS 创建前预演（只读）")
    ap.add_argument("--region", default="待控制台确认")
    ap.add_argument("--vpc_id", default="待控制台确认")
    ap.add_argument("--subnet_id", default="待控制台确认")
    ap.add_argument("--security_group", default="待控制台确认")
    args = ap.parse_args()

    plan = {
        "mode": "dry-run（只读预演，未创建任何资源）",
        "required_params": {
            "region": args.region or "cn-southwest-2",
            "vpc_id": args.vpc_id or "待控制台核对实际ID",
            "subnet_id": args.subnet_id or "待控制台核对实际ID",
            "az": "cn-southwest-2e（与 ECS 同 AZ，创建前核对）",
            "spec_code": "redis.single.xu1.tiny.256", "capacity_mb": 256,
            "instance_name": "reflexid-redis", "billing_mode": "ondemand(按需)",
            "public_access": False,
            "security_group": "该规格不支持安全组，创建后配白名单仅允许 192.168.0.160",
        },
        "required_permissions": [
            "DCS FullAccess（或最小化 dcs:instance:create / vpc:*/ecs:securityGroup 相关）",
            "同 VPC/子网访问权限；委托/委托管理员按控制台要求",
        ],
        "precheck": [
            "同 region / 同 availability_zone 于 ECS",
            "同 VPC / 同 subnet 于 ECS（应用走私网连接）",
            "安全组放行 6379（仅允许应用 ECS 私网地址）",
            "代金券 50 元适用范围（费用中心核实）",
        ],
        "recommended_direction": "同区域 + 同 VPC + 单机/基础版/最小内存 + 按需计费；未经用户确认不选主备/更大内存",
        "purchase_status": "未购买",
        "note": "本预演不创建任何资源；下单需用户显式确认。",
    }
    print(json.dumps(plan, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
