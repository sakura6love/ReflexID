---
name: reflexid-ecs-deploy
description: ReflexID 项目专用的“复用现有 ECS 的增量发布”技能。默认只读预演（不创建 ECS/EIP/任何收费资源），输出目标版本、变更清单、备份/发布/健康检查/回滚计划；真实执行需显式 --apply，复用已验证的“备份应用+DB→同步→写版本→重启单 worker→健康检查→失败回滚”流程，账号密码服务器端生成不进日志。仅面向现有 ECS 增量发布，不创建 RDS/Redis 等收费资源。
---

# reflexid-ecs-deploy（项目级自定义 Skill）

补足第三方 `auto-deploy`（创建式部署、不支持复用现有 ECS、不创建 RDS/Redis）的空白：本技能只面向**现有 ECS 的增量发布**，复用 ReflexID 已实测发布流程，默认只读预演。

## 能力
- `scripts/preflight.py`：只读预演（版本/变更/备份/发布/健康/回滚计划），不联网、不改线上。
- `scripts/deploy.py`：**真实增量发布**（`--apply`）：
  1. 备份应用目录(tar)+ 数据库(cp) 到 `/opt/reflexid/backups`，记录 sha256；
  2. SFTP 同步 11 个产品文件到 `/opt/reflexid/app`；
  3. 写 `.env`：初始管理员/配送员账号密码**服务器端随机生成**写入（不回显）、`SESSION_TTL_SECONDS`、`COOKIE_SECURE`、`REFLEXID_DEPLOY_VERSION`；
  4. 清 pycache → `systemctl restart reflexid`（单 worker）→ `nginx -t` + reload；
  5. 验证：/api/health(version)、/api/ready、未登录 401、admin/courier 登录、登出失效、登录页、资源版本注入、camera.js 首帧门控。
  6. 任一步失败 → **自动回滚**（解压 app 备份 + 还原 DB + 重启）。
  - 日志写入 `logs/deploy-<ts>.log`（脱敏，不含密码/凭据）。

## 安全
- 不创建 ECS/EIP 等收费资源；保留现有 ECS/数据/证书/环境。
- SSH 凭据从 `REFLEXID_SSH_*` 环境变量或本地被忽略文件读取；应用初始账号密码仅在服务器端生成写入 `.env`，绝不进入聊天、代码或日志。
- 默认 dry-run；真实发布需 `--apply`。

## 用法
```bash
# 只读预演
python scripts/preflight.py --repo <项目路径>
# 真实发布（需凭据，且经授权）
python scripts/deploy.py --repo <项目路径> --version <部署版本> --apply
```

## 与第三方 auto-deploy 的区别
| 维度 | auto-deploy（第三方，user 级） | reflexid-ecs-deploy（本项目自定义，project 级） |
|---|---|---|
| 资源 | Terraform 新建 ECS/EIP/安全组 | 复用现有 ECS，不新建 |
| 默认 | 可创建资源 | 只读预演，`--apply` 才发布 |
| DB/缓存 | 不创建 RDS/Redis | 遵循现有 SQLite/内存（RDS/DCS 未接） |
| 目标 | 通用单机 Web 部署 | ReflexID 增量发布（备份/回滚/健康检查/账号初始化） |

> 许可证：本自定义 Skill 为 ReflexID 项目自研源码，随项目提供；第三方 `auto-deploy` 仓库未附许可证，**不随本项目再分发**，仅按来源本地安装。
