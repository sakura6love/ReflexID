#!/usr/bin/env python3
"""DCS 资源只读勘察：ECS 区域/可用区/私网段/子网/端口占用。

只读、无副作用；不调用任何云 API 做资源发现；元数据不可得项标「待控制台确认」，不猜 ID。
建议在目标 ECS 上运行（可读 169.254.169.254 元数据）。输出 JSON。
"""

from __future__ import annotations

import json
import subprocess
import time


def _sh(cmd: str, timeout: int = 8) -> str:
    try:
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return (r.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        return f"__ERR__:{type(exc).__name__}"


def item(value, cmd, status, raw=""):
    return {"value": value, "cmd": cmd, "status": status, "raw": raw[:400]}


def main() -> None:
    meta_raw = _sh("curl -s --max-time 4 http://169.254.169.254/openstack/latest/meta_data.json")
    region = az = None
    vpc_id_meta = None
    if meta_raw and not meta_raw.startswith("__ERR__") and meta_raw.strip().startswith("{"):
        try:
            meta = json.loads(meta_raw)
            region = meta.get("region_id") or meta.get("region") or (meta.get("availability_zone", "").rsplit("-", 1)[0] or None)
            az = meta.get("availability_zone")
            vpc_id_meta = (meta.get("meta") or {}).get("vpc_id")
        except Exception:  # noqa: BLE001
            pass
    ipaddr = _sh("ip -4 addr")
    route = _sh("ip route")
    listeners = _sh("ss -lntp 2>/dev/null | grep -E ':6379|:6379' || true")

    inventory = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "read_only": True,
        "note": "只读勘察，未调用云 API；vpc_id/subnet_id/security_group 以控制台为准，不猜 ID",
        "region": item(region or "待控制台确认", "curl 169.254.169.254/.../meta_data.json", "verified" if region else "unverified", meta_raw),
        "availability_zone": item(az or "待控制台确认", "meta availability_zone", "verified" if az else "unverified"),
        "private_ipv4": item(_first_private(ipaddr), "ip -4 addr", "verified" if ipaddr and not ipaddr.startswith("__ERR__") else "unverified", ipaddr),
        "subnet_cidr": item(_subnet(route), "ip route", "verified" if route and not route.startswith("__ERR__") else "unverified", route),
        "vpc_id": item(vpc_id_meta or "待控制台确认", "meta.meta.vpc_id（ECS 元数据，只读）", "verified" if vpc_id_meta else "unverified"),
        "security_group": item("待控制台确认", "-（不调用云 API，不猜 ID）", "unverified"),
        "redis_port_listener": item("占用" if listeners.strip() else "未监听(6379)", "ss -lntp | grep 6379", "verified", listeners),
    }
    print(json.dumps(inventory, ensure_ascii=False, indent=2))


def _first_private(ipaddr: str) -> str:
    for line in ipaddr.splitlines():
        parts = line.split()
        if "inet " in line:
            ip = line.split("inet ", 1)[1].split("/")[0].strip()
            if ip.startswith(("10.", "192.168.", "172.")):
                return ip
    return "未识别"


def _subnet(route: str) -> str:
    for line in route.splitlines():
        if line and not line.startswith("default") and "/" in line:
            parts = line.split()
            if parts:
                return parts[0]
    return "未识别"


if __name__ == "__main__":
    main()
