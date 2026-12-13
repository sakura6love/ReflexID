# CodeArts 与 Skills 实践

> 本期 DCS 阶段更新见 `docs/云服务与缓存接入与运维.md`：新增自定义 `reflexid-dcs-redis`（勘察/预演/报价/创建 dry-run，默认不创建）；`reflexid-ecs-deploy` 增补 `deploy.py` 双备份+发布前校验、`audit_version.py` 只读版本核对。区分：第三方 auto-deploy / 自定义 reflexid-ecs-deploy、reflexid-dcs-redis / 云数据库未接（RDS 未用，DCS 未购买）。

记录本次需求理解、代码生成、测试、问题修复、Skills 调用与部署准备的真实过程；**不虚构任何 Skill、执行记录或云服务接入**。

## 1. 需求理解
在“基于华为云产品打造 AI 创新应用”赛题下，阶段三要求：①访问权限整改（登录/会话/角色/归属/受控图片/迁移/隔离测试）；②安装审查赛事 `auto-deploy` Skill 并补齐项目级发布 Skill；③RDS/Redis 业务适配（保留 SQLite 降级）；④交付 5 份文档；⑤本地验收、不发布、不购买。

## 2. Skills 机制与目录（实测）
- 机制（官方文档 `codeartsagent_ug_0024.md` / `desktop_0014.md`）：Skill = `SKILL.md`(含 YAML frontmatter `name`/`description`) + 可选脚本/资源的结构化目录；支持本地/云端/技能中心。
- 本机目录（实测）：用户级 `~/.codeartsdoer/skills/`（本阶段安装 auto-deploy 于此）；项目级 `<repo>/.codeartsdoer/skills/`（本阶段自定义 reflexid-ecs-deploy 于此）；系统/企业内置位于 `~/.codeartsdoer/cache/{system,enterprise}/skills/`。

## 3. 第三方 Skill：auto-deploy（仅安装审查，不执行资源操作）
| 项 | 值（真实） |
|---|---|
| 来源 | https://gitcode.com/weixin_43883336/auto-deploy |
| 安装路径 | `~/.codeartsdoer/skills/auto-deploy` |
| 版本(commit) | `971a801cf0917f2e86365d09b0ed58a93ca27262`（2026-08-04） |
| 许可证 | **仓库未提供 LICENSE 文件**（未虚构许可证） |
| 结构 | SKILL.md / README.md / auto-deploy-case-study.md / scripts(21个) / templates / tests |
| 定位 | 单机 ECS Web 应用**创建式**部署（Terraform 建 ECS/EIP/安全组/VPC/KPS） |
| 明确 out-of-scope | Kubernetes/CCE/多ECS/LB/**RDS/Redis/OBS/MQ/ELB** |
| 静态安全审查 | 脚本无任何外部 URL、无 smtp/webhook/base64/外传关键字；仅从环境读取华为云 AK/SK 供 Terraform 用 |
| 是否执行 | **未执行任何其脚本**；未创建/销毁任何资源 |
| 凭据边界 | 未向其提供长期 AK/SK 或 root 密码 |

## 4. 自定义 Skill：reflexid-ecs-deploy（项目级，只读预演）
| 项 | 值 |
|---|---|
| 路径 | `.codeartsdoer/skills/reflexid-ecs-deploy/`（SKILL.md + scripts/preflight.py + README.md） |
| 定位 | **复用现有 ECS 的增量发布**；默认只读预演，不创建 ECS/EIP/收费资源 |
| 预演内容 | 目标版本(HEAD)、变更清单、差异统计、备份/发布/健康检查/回滚计划 |
| 安全 | 不联网、不改线上、不读取/打印凭据 |

**预演实测输出（`python scripts/preflight.py --repo <repo>`）**：分支 `feat/product-demo`，HEAD `e91cd52`，列出本轮变更（app.py/db.py/api.js/app.js 修改 + auth.py/session_cache.py/login.* /tests/migrate 等新增）与差异统计，并打印备份/发布/健康/回滚计划。为真实运行结果。

## 5. Skills 加载验证（listSkills 实测）
- 安装前：45 个已激活技能，**无** ECS/RDS/DCS 技能。
- 安装后：**47 个**，新增两项且均 `enabled`：
  - `auto-deploy`（scope=**user**，第三方）
  - `reflexid-ecs-deploy`（scope=**project**，自定义）
- 明确区分：**第三方已有 Skill**（auto-deploy，user）vs **自定义 Skill**（reflexid-ecs-deploy，project）；后者是真正带 SKILL.md 的工程级技能，**非普通脚本冒充**。

## 6. 代码生成与测试（真实）
- 新增：`auth.py`、`session_cache.py`、`login.html`、`login.js`；修改 `app.py`（鉴权/归属/受控图片/诊断/去重缓存）、`db.py`（users/sessions/owner_id/ensure_schema）、`api.js`（401/凭据）、`app.js`（启动鉴权）；新增测试 `test_auth_isolation.py`、`test_db_pg_compat.py`、`test_session_cache.py`；迁移脚本 `migrate_add_owner_and_users.py`。
- 测试结果：**42 passed**（含两用户隔离 12 项、PG 兼容/迁移 4 项、缓存 5 项、既有 15+ 部署版本 7 项）。
- 问题修复：迁移脚本/隔离测试联调中修正了顺序与夹具隔离；`scan_ping` 鉴权补漏。

## 7. 部署准备（不发布）
- 用 `reflexid-ecs-deploy` 只读预演；复用阶段一已验证的“备份→增量同步→写版本→重启→健康检查→回滚”流程。
- **本轮未发布到生产**，线上仍为 `e91cd52`；待用户授权与 RDS/DCS 决策后再执行。

## 8. 与自动部署 Skill 的取舍
`auto-deploy` 不支持复用现有 ECS（会新建资源），故本项目自研 `reflexid-ecs-deploy` 实现“现有 ECS 增量发布 + 只读预演”，二者并存、明确区分用途。

## 9. 第四阶段：真实增量发布（本次实施）
- **自定义 Skill 真实调用**：使用项目级 `reflexid-ecs-deploy` 的 `scripts/deploy.py --apply` 完成一次**真实增量发布**（复用现有 ECS，单 worker）。流程：备份应用(tar)+数据库(cp) → SFTP 同步 11 个产品文件 → `.env` 写入初始账号/密钥/版本（**账号密码服务器端随机生成，不回显、不入聊天/日志**）→ 启动自动迁移（`owner_id`/`users`/`sessions`，历史任务 `owner_id=''` 无主仅管理员可见）→ 重启 → 验证 → 失败自动回滚。脱敏日志：`logs/deploy-<ts>.log`。
- **Skill 交付位置**：自定义 Skill 源码随仓库交付于 `skills/reflexid-ecs-deploy/`（可复现），因 `.codeartsdoer/` 被 `.gitignore` 忽略，故另置于 `skills/` 以避免无法随项目交付。
- **第三方 vs 自定义 vs 云数据库（明确区分）**：
  - 第三方 `auto-deploy`（`https://gitcode.com/weixin_43883336/auto-deploy`，commit `971a801`，**无 LICENSE**）：仅按来源本地安装、**不再分发**；为创建式部署，不创建 RDS/Redis。
  - 自定义 `reflexid-ecs-deploy`（project 级）：本次真实发布所用；复用现有 ECS、含备份/回滚/健康检查。
  - **云数据库接入（RDS PostgreSQL / DCS Redis）：尚未完成**。本轮继续使用 SQLite + 内存缓存；RDS/DCS 仅在代码层适配（`REFLEXID_DATABASE_URL` / `REDIS_URL` 可切换，保留 SQLite/内存降级），**待实际报价与代金券确认后再开通与联调**，未在云端验证、不虚构。
