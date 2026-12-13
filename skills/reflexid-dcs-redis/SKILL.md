---
name: reflexid-dcs-redis
description: ReflexID 专用的华为云 DCS Redis 资源创建准备技能（默认只读/预演，不创建、不购买）。提供 ECS 区域/VPC/子网只读勘察、同区域同 VPC 最低按需方案预演、报价单模板（取不到真实单价即“待控制台确认”，禁止虚构）与 create dry-run。真实创建需显式 --apply + 授权凭据，且用户确认后方可下单。
---

# reflexid-dcs-redis（自定义，project 级）

> 来源：ReflexID 项目自研（自定义）。与第三方 `auto-deploy`（创建 ECS，明确不含 RDS/Redis）无关——本 Skill 专用于 **DCS Redis 创建准备**，默认 dry-run，不创建、不购买任何收费资源。

## 脚本
- `scripts/inspect_resources.py`：只读勘察 ECS 区域/可用区/私网段/子网 CIDR/端口占用；元数据不可得项标「待控制台确认」，**不猜 ID、不调云 API 做资源发现**。
- `scripts/preflight.py`：列出创建所需参数/权限/校验项，给出「同区域、同 VPC、最低按需」方案方向，默认只读预演。
- `scripts/quote.py`：生成报价单模板；`price_source` 取不到真实单价即「待控制台确认」，`hourly/24h/48h` 留空，**禁止估算**；`purchase_status` 恒为「未购买」。
- `scripts/create_dcs.py`：创建编排，默认 `--dry-run` 仅打印计划；`--apply` 需「显式确认 + 环境变量凭据」，代码路径明确，本阶段不执行。

## 安全边界
- 默认 dry-run；不联网创建、不下单、不收费。
- 凭据仅从环境变量读取，不入日志/聊天/代码。
- 不处理数据持久化（持久化由 SQLite 负责）。

## 证据
- 运行输出可落 `logs/`；区分「本地预演证据」与「云端真实创建证据」；本阶段证据均为「本地预演/未创建资源」。

## IAM 最小权限清单（`--apply` 前预检；以华为云 IAM 实际策略为准，不虚构精确 code）
- DCS 实例：创建(create)、查询/列表(list/get)、失败清理删除(delete，仅限自建失败实例且显式授权)；
- DCS 白名单/访问控制：配置白名单（该规格不支持安全组，创建后仅允许应用 ECS 私网 `192.168.0.160`）；
- VPC/子网：只读（核对 `vpc_id/subnet_id`）；
- ECS：只读（核对私网/可用区/关联网络）；
- 授权范围：限项目/区域最小范围，禁用账户级 FullAccess；凭据仅环境变量注入，不入日志/聊天/代码。
