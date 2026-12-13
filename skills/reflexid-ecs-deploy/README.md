# reflexid-ecs-deploy

ReflexID 项目级自定义 Skill：**复用现有 ECS 的增量发布（默认只读预演）**。

- 运行预演：`python scripts/preflight.py --repo <项目路径>`
- 默认**不创建** ECS/EIP 等收费资源、不改线上、不读打印凭据。
- 真实发布需显式授权，复用既有“备份→增量同步→写版本→重启→健康检查→回滚”流程。

与第三方 `auto-deploy` Skill 定位不同（后者为创建式单机部署，不支持复用现有 ECS、不创建 RDS/Redis）。
