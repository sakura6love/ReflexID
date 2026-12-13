# skills/ — 项目自带 Skills 源码（随仓库交付）

本目录存放 **ReflexID 自研的自定义 Skill 源码**，随仓库交付、可复现（不依赖被 `.gitignore` 忽略的 `.codeartsdoer/`）。

## reflexid-ecs-deploy（自定义，project 级）
- 作用：复用现有 ECS 的增量发布（默认只读预演；`--apply` 真实发布，含备份/回滚/健康检查/账号初始化）。
- 入口：`scripts/preflight.py`（只读预演）、`scripts/deploy.py`（真实发布）。
- 许可证：项目自研，随本项目提供。

## 关于第三方 auto-deploy
- 第三方 `auto-deploy` Skill 来源：https://gitcode.com/weixin_43883336/auto-deploy （commit `971a801`，**仓库未附许可证文件**）。
- 出于许可证与合规考虑，**本仓库不再分发该第三方代码**；如需使用请按来源自行安装到本地技能目录（`~/.codeartsdoer/skills/auto-deploy`）。
