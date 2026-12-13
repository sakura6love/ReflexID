#!/usr/bin/env python3
"""DCS Redis 创建编排（默认 dry-run；--apply 需要确认 + 安全注入凭据 + 华为云 SDK）。

安全边界：
- 默认 dry-run：只校验参数并打印完整创建计划、费用摘要与待确认项，**不创建、不下单、不联网写**。
- --apply：需 `--confirm` + 环境变量 `HW_ACCESS_KEY/HW_SECRET_KEY/REFLEXID_REDIS_PASSWORD`；
  缺任一 → 拒绝并仅打印计划（绝不静默假成功）。
- **幂等**：创建前先 list 查同名实例，存在即停止，避免重复创建计费。
- **异步轮询**：创建后按 instance_id 轮询状态，有限次 + 总超时，三态 RUNNING/ERROR/TIMEOUT。
- **失败清理**：仅对「本次自建的失败实例 + 显式授权」删除；绝不动非本能力创建的实例、绝不算计划外资源。
- 凭据仅从环境变量读取；证据写 logs/dcs-<ts>.json，脱敏，不含密码/AK/SK/完整连接串。

字段名以华为云 DCS OpenAPI（huaweicloudsdkdcs）官方文档为准，本脚本按官方 SDK 调用；SDK 缺失时快速失败并提示安装与 IAM 权限。
"""

from __future__ import annotations

import argparse
import json
import os
import time
import pathlib

# 用户已在控制台确认的口径（其余单价不臆造）
CONFIRMED = {
    "region": "cn-southwest-2",
    "spec_code": "redis.single.xu1.tiny.256",
    "capacity_mb": 256,
    "billing_mode": "ondemand",
    "quantity": 1,
    "hourly_price": 0.02,
    "instance_name": "reflexid-redis",
    "az": "cn-southwest-2e",  # 与 ECS 同 AZ（创建前核对实际 ID/可用区）
    "port": 6379,
    "public_access": False,
    "password_auth": True,
    "security_group_unsupported": True,  # 该规格不支持安全组，创建后走白名单
    "whitelist_allow": "192.168.0.160",  # 仅允许应用 ECS 私网
}
OUT_DIR = pathlib.Path(__file__).resolve().parent.parent.parent.parent / "logs"


def _cost() -> dict:
    hp = CONFIRMED["hourly_price"]
    return {"hourly_price": hp, "quantity": 1, "cost_24h": round(hp * 24, 2),
            "cost_48h": round(hp * 48, 2), "price_source": "用户控制台确认", "note": "48h=hourly×48；其余单价不臆造"}


def build_plan(params: dict, mode: str) -> dict:
    missing = [k for k in ("region", "vpc_id", "subnet_id") if not params.get(k)]
    mismatch = []
    if params.get("ecs_region") and params["region"] != params["ecs_region"]:
        mismatch.append("region!=ecs_region")
    if params.get("ecs_vpc_id") and params.get("vpc_id") and params["vpc_id"] != params["ecs_vpc_id"]:
        mismatch.append("vpc_id!=ecs_vpc_id")
    if params.get("ecs_subnet_id") and params.get("subnet_id") and params["subnet_id"] != params["ecs_subnet_id"]:
        mismatch.append("subnet_id!=ecs_subnet_id")
    return {
        "mode": mode,
        "apply_executed": False,
        "purchase_status": "未购买",
        "target": {
            "instance_name": CONFIRMED["instance_name"],
            "region": params.get("region") or CONFIRMED["region"],
            "az": params.get("az") or CONFIRMED["az"],
            "spec_code": CONFIRMED["spec_code"], "capacity_mb": CONFIRMED["capacity_mb"],
            "billing_mode": CONFIRMED["billing_mode"], "quantity": CONFIRMED["quantity"],
            "vpc_id": params.get("vpc_id") or "待控制台核对实际ID",
            "subnet_id": params.get("subnet_id") or "待控制台核对实际ID",
            "port": CONFIRMED["port"], "public_access": CONFIRMED["public_access"],
            "password_auth": CONFIRMED["password_auth"],
            "whitelist_allow": CONFIRMED["whitelist_allow"],
            "security_group": "该规格不支持安全组，创建后配置白名单",
        },
        "missing_params": missing,
        "mismatch": mismatch,
        "cost": _cost(),
        "pending_confirm": ["确认报价 ¥0.02/小时(48h≈¥0.96)与规格", "授权 --apply 真实创建",
                            "VPC/子网/AZ 实际ID核对", "凭据(HW_ACCESS_KEY/HW_SECRET_KEY/实例密码)安全注入"],
        "note": "默认 dry-run 不创建、不下单；--apply 需 --confirm + 环境变量凭据。",
    }


def write_evidence(plan: dict, step: str, result: str, extra: dict | None = None) -> str:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ev = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": plan["mode"], "step": step,
        "result": result, "environment": "本地预演" if plan["mode"] == "dry-run" else "真实创建",
        "desensitized": True, "apply_executed": plan.get("apply_executed", False),
        "purchase_status": plan["purchase_status"], "target": plan["target"], "cost": plan["cost"],
    }
    if extra:
        ev.update(extra)
    path = OUT_DIR / f"dcs-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def make_client():
    """真实调用入口：优先 huaweicloudsdkdcs；SDK 不可用则抛错（禁止假成功）。"""
    try:
        from huaweicloudsdkcore.auth.credentials import BasicCredentials
        from huaweicloudsdkdcs.v2 import DcsClient
        from huaweicloudsdkdcs.v2.region.dcs_region import DcsRegion
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "huaweicloudsdkdcs 未安装或不可用：请 `pip install huaweicloudsdkdcs`，"
            "并确保具备 DCS 创建/查询最小 IAM 权限；已中止，未创建任何资源"
        ) from exc
    ak = os.environ.get("HW_ACCESS_KEY")
    sk = os.environ.get("HW_SECRET_KEY")
    project_id = os.environ.get("REFLEXID_PROJECT_ID") or os.environ.get("HW_PROJECT_ID")
    region = CONFIRMED["region"]
    creds = BasicCredentials(ak, sk, project_id) if project_id else BasicCredentials(ak, sk)
    return DcsClient.new_builder().with_credentials(creds).with_region(DcsRegion.value_of(region)).build()


def dedupe_check(client, name: str) -> bool:
    """幂等查重：存在同名实例返回 True。字段名以官方 SDK 为准。"""
    try:
        from huaweicloudsdkdcs.v2 import ListInstancesRequest
        resp = client.list_instances(ListInstancesRequest(name=name))
        instances = getattr(resp, "instances", None) or []
        return any(getattr(i, "name", "") == name for i in instances)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"查重失败（权限/网络）：{type(exc).__name__}；已中止，绝不跳过查重直接创建") from exc


def do_create(client, params: dict) -> str:
    """真实创建：调用 SDK CreateInstance。返回 instance_id。字段名以官方文档为准。"""
    from huaweicloudsdkdcs.v2 import CreateInstanceRequest, CreateInstanceBody  # 官方模型
    body = CreateInstanceBody(
        name=CONFIRMED["instance_name"], engine="Redis", engine_version="5.0",
        capacity=CONFIRMED["capacity_mb"] / 1024.0, spec_code=CONFIRMED["spec_code"],
        vpc_id=params["vpc_id"], subnet_id=params["subnet_id"],
        password=os.environ.get("REFLEXID_REDIS_PASSWORD"),
        no_password_access=False,  # 开启密码认证
        enable_publicip=False,     # 关闭公网访问
        port=CONFIRMED["port"],
        az_codes=[CONFIRMED["az"]],  # 官方字段名 az_codes
    )
    resp = client.create_instance(CreateInstanceRequest(body=body))
    return getattr(resp, "instance_id", "") or (getattr(resp, "instance", None) and resp.instance.instance_id) or ""


def poll_status(client, instance_id: str, times: int = 12, interval: int = 10) -> str:
    from huaweicloudsdkdcs.v2 import ShowInstanceRequest
    for _ in range(times):
        try:
            resp = client.show_instance(ShowInstanceRequest(instance_id=instance_id))
            status = getattr(resp, "status", "") or ""
        except Exception:  # noqa: BLE001
            status = ""
        if str(status).upper() in ("RUNNING", "SUCCESS"):
            return "RUNNING"
        if str(status).upper() in ("ERROR", "FAILED", "CREATE_FAILED"):
            return "ERROR"
        time.sleep(interval)
    return "TIMEOUT"


def cleanup(client, instance_id: str) -> str:
    """仅删除本次自建失败实例（需 --confirm 已授权）；字段名以官方 SDK 为准。"""
    try:
        from huaweicloudsdkdcs.v2 import DeleteInstanceRequest
        client.delete_instance(DeleteInstanceRequest(instance_id=instance_id))
        return "DELETED"
    except Exception as exc:  # noqa: BLE001
        return f"CLEANUP_FAIL:{type(exc).__name__}（保留实例与证据供人工处理）"


def main() -> None:
    ap = argparse.ArgumentParser(description="DCS Redis 创建编排（默认 dry-run）")
    ap.add_argument("--region", default=CONFIRMED["region"])
    ap.add_argument("--vpc_id", default="")
    ap.add_argument("--subnet_id", default="")
    ap.add_argument("--az", default=CONFIRMED["az"])
    ap.add_argument("--instance", default=CONFIRMED["instance_name"])
    ap.add_argument("--ecs_region", default="")
    ap.add_argument("--ecs_vpc_id", default="")
    ap.add_argument("--ecs_subnet_id", default="")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    args = ap.parse_args()

    params = {"region": args.region, "vpc_id": args.vpc_id, "subnet_id": args.subnet_id, "az": args.az,
              "ecs_region": args.ecs_region, "ecs_vpc_id": args.ecs_vpc_id, "ecs_subnet_id": args.ecs_subnet_id}
    mode = "apply" if args.apply else "dry-run"
    plan = build_plan(params, mode)

    if not args.apply:
        plan["result"] = "dry-run：仅打印计划，未创建、未下单"
        ev = write_evidence(plan, "validate", plan["result"])
        plan["evidence"] = ev
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return

    # ---- --apply ----
    creds_ok = bool(args.confirm and os.environ.get("HW_ACCESS_KEY") and os.environ.get("HW_SECRET_KEY")
                    and os.environ.get("REFLEXID_REDIS_PASSWORD"))
    if not creds_ok:
        plan["result"] = "拒绝：缺少 --confirm 或环境变量凭据(HW_ACCESS_KEY/HW_SECRET_KEY/REFLEXID_REDIS_PASSWORD)；未创建"
        ev = write_evidence(plan, "validate", plan["result"])
        plan["evidence"] = ev
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    if plan["missing_params"] or plan["mismatch"]:
        plan["result"] = "拒绝：参数缺失或不一致"; plan["evidence"] = write_evidence(plan, "validate", plan["result"])
        print(json.dumps(plan, ensure_ascii=False, indent=2)); return

    try:
        client = make_client()
        if dedupe_check(client, CONFIRMED["instance_name"]):
            plan["result"] = "已存在同名实例 reflexid-redis，不重复创建；未创建"
            plan["evidence"] = write_evidence(plan, "dedupe_check", plan["result"])
            print(json.dumps(plan, ensure_ascii=False, indent=2)); return
        instance_id = do_create(client, params)
        plan["apply_executed"] = True; plan["instance_id"] = instance_id
        status = poll_status(client, instance_id)
        plan["status"] = status
        if status == "ERROR":
            plan["cleanup"] = cleanup(client, instance_id)
        plan["result"] = f"创建流程结束 status={status}"
        plan["evidence"] = write_evidence(plan, "poll", plan["result"], {"instance_id": instance_id, "status": status})
    except Exception as exc:  # noqa: BLE001
        plan["result"] = f"失败：{type(exc).__name__}（未静默假成功；详见提示）"
        plan["error"] = str(exc)[:300]
        plan["evidence"] = write_evidence(plan, "create", plan["result"])
    print(json.dumps(plan, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
