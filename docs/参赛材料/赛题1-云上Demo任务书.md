# 赛题1 对齐判断与云上 Demo 任务书

> 依据：赛题1《基于华为云产品打造 AI 创新应用》（2026-12-13 由用户提供）
> 结论：**当前项目形态不符合赛题1 的强制要求**——赛题1 要的是"云上部署 + 可视化 Demo 页面 + RDS/Redis 等服务接入 + CodeArts 智能体开发实践"，我们目前是本地 CPU 脚本 + 本地标注页。
> 距截止（12/15）剩约 2 天，必须在 12/13 完成云上最小闭环，否则材料写得再好也不符合赛题。

---

## 一、评分逻辑判断（先想清楚评委在看什么）

赛题1 考的不是"OCR 准确率多高"，而是四件事：

| 评什么 | 对应赛题原文 | 我们的素材 |
|---|---|---|
| 云上能跑、可演示 | "云上部署，通过可视化 Demo 页面展示核心功能与交互流程" | 目前无，需从零做 |
| CodeArts 智能体的开发价值 | "体现华为云产品在需求理解、代码生成、项目构建、问题修复、部署上线等环节的使用价值" | **强**：本项目每一轮修复都是 CodeArts 做的，有真实记录 |
| 华为云服务真实接入 | "关联 RDS、REDIS 等华为云服务的快速开通创建" | 目前无，需开通 |
| 开源交付完整 | "源代码、依赖环境、部署指导、使用文档、许可证、Demo 截图或演示视频" | 部分有（GitHub 仓库、requirements-lock.txt），缺 LICENSE/部署指导/截图 |

**因此主叙事调整为**：

> 用 CodeArts 智能体把"反光铭牌双码核验"这个真实业务问题，从想法做到云上可演示应用；RDS 存核验任务与结果，Redis 缓存连拍会话，MaaS 生成核验说明。

我们那套真实实验数据（0° 2/21 → 方向校正 12/21，单帧一律 review）**降为第 4 章"AI 能力可信度与边界"的背书**，不作为主卖点。理由是：赛题1 不评算法先进，而"会拒识、不吹数"恰好证明这是可交付的工程而不是 demo 玩具。

---

## 二、差距表（照这张表补）

| 赛题要求 | 现状 | 12/13 必须做的动作 |
|---|---|---|
| 云上部署 | 本地 `uvicorn 127.0.0.1:8000` | ECS/容器部署，公网可访问 URL |
| 可视化 Demo 页面 | 只有 `backend/annotation_app.py`（内部标注工具） | 新建产品页：上传 → 框两区 → 识别 → 核验结论 |
| RDS | 无任何数据库 | 开通 RDS PostgreSQL，落 4 张表 |
| Redis | 无 | 开通 Redis，缓存采集会话（TTL 30min） |
| MaaS/大模型 | 无 | 可选但强烈建议：用 MaaS 生成"核验说明/异常原因"，体现 AI 应用 |
| OBS | 无 | 可选：原图与裁剪存档 |
| CodeArts 使用证据 | 一直在用，但没留档 | 立刻开始截图存档：需求→代码→修 bug→部署日志 |
| 开源交付 | GitHub 仓库 + 依赖锁 | 补 LICENSE、`docs/部署指导.md`、`docs/使用文档.md`、演示截图/视频 |

---

## 三、最小云上架构（2 天能落地，不多做）

```
浏览器
  │  (HTTP 80/443)
Nginx ──→ FastAPI (backend/product_app.py)  ← 复用 ocr_engine / sn_extractor / sn_parse / quality
                 │            │
                 │            ├── RDS PostgreSQL：task / region / decision / audit
                 │            └── Redis：session 缓存（上传→框选→识别）
                 └── PaddleOCR CPU 推理（PP-OCRv5，已有）
                          └── (可选) OBS：原图与裁剪存档
                          └── (可选) MaaS：核验说明生成
```

关键取舍（已定，不再讨论）：

1. **不做 ModelArts 训练**。2 天无法收敛，写进"后续规划"。
2. **不做多帧**。没有可靠真实连拍会话，多帧只能假造；Demo 里单帧显示 `review` 是设计使然，如实展示。
3. **标注页不进 Demo**。它是内部工具，当产品页会被评委看穿。
4. **双区域人工框选**，如实声明"无自动定位"。
5. **模型不静默替换**。若 ECS 内存不足需换 mobile 模型，必须在报告里写明差异并重跑受影响样本。

---

## 四、2 天排期

| 时间 | 谁 | 产出 |
|---|---|---|
| 12/13 上午 | 你 | 华为云账号/代金券确认；开通 ECS + RDS + Redis；给 CodeArts 权限 |
| 12/13 下午 | CodeArts | `backend/product_app.py` + 产品页 + RDS/Redis 接入（本地先跑通） |
| 12/13 晚 | CodeArts | Docker 化 + 部署到 ECS + 公网冒烟（上传一张样张拿到 review） |
| 12/13 晚 | 我 | 审查接口/落库/错误处理，标出不能写进材料的点 |
| 12/14 上午 | 你+CodeArts | device2 首批标注（若已标完则跑同配置验证）→ 数据表定稿 |
| 12/14 下午 | 你 | 录验证视频（一镜到底，含失败案例）、截 CodeArts 证据 |
| 12/14 晚 | 我 | 材料定稿：README、部署指导、使用文档、LICENSE、答辩 Q&A |
| 12/15 | 你 | commit + tag，GitHub 发布，按官方入口提交 |

**最大不确定性是云资源开通**（账号、实名、代金券、规格、安全组），这件事只有你能做，今天就做。

---

## 五、给 CodeArts 的任务书（直接粘贴）

```text
请在 D:\Desktop\ReflexID 完成"云上可演示 Demo"改造，服务于华为 ICT 创新赛赛题1《基于华为云产品打造 AI 创新应用》。

先读：AGENTS.md、backend/server.py、backend/annotation_app.py、backend/ocr_engine.py、
backend/sn_extractor.py、backend/multiframe.py、backend/quality.py、requirements.in、docs/ 下全部文档。

硬约束：
- 不修改 dataset/raw 下原始照片，不改已确认标注（annotation_work.csv 中 region_status=confirmed 的行）。
- device3 保持留出，不运行预测、不用于调参。
- 不放宽核验阈值；单帧结果保持 review。
- 不新增前端构建工具，用普通 HTML/JS 单页。
- 不静默更换 OCR 模型或版本；如必须更换，说明原因并重跑受影响样本。

阶段 A：云资源（我已在华为云控制台开通，你把连接信息接入 .env）
- RDS PostgreSQL 与 Redis 均使用内网地址；凭据只写 deploy/.env（加入 .gitignore），不得写入代码或提交。
- 若我尚未提供连接信息，先用 docker-compose 在本机起 postgres:15 与 redis:7 完成开发与测试，云上只替换 .env。

阶段 B：产品 Demo（与标注工具分离）
1. 新建 backend/product_app.py：
   - GET  /               单页 Demo（上传、拖拽两个矩形框、识别、展示结果）
   - POST /api/session    上传图片，返回 session_id、宽高；图片存 OBS 或本地 deploy/data/，Redis 记 session（TTL 1800s）
   - POST /api/recognize  {session_id, regions:[{role:"printed"|"engraved", box:{x,y,w,h}}]}
     复用 ocr_engine 四方向预测 + sn_parse.strip_label_prefix + sn_extractor 区域校验；
     返回每侧 raw_text / predicted_sn / angle / score / status，以及 fuse_dual_code 的 decision 与 reason。
   - GET  /api/tasks      最近任务列表（从 RDS 读）
   - GET  /api/tasks/{id} 单任务详情
2. RDS 建表（启动时幂等创建）：
   tasks(id uuid pk, filename, width, height, status, created_at)
   regions(id, task_id, role, box_json, angle, raw_text, predicted_sn, score, status)
   decisions(task_id pk, printed_sn, engraved_sn, decision, reason, created_at)
   audit(id, task_id, action, detail_json, created_at)
3. Redis 只做会话缓存与短时结果，不作为唯一存储；RDS 落库失败必须报错，不允许"演示能看但库里没有"。
4. 错误处理：空图、超大图、非法框、越界、OCR 失败分别返回明确错误码与中文提示，不得返回伪成功结果。
5. 前端页面要求：显示两侧实际参与识别的裁剪图（让评委看到证据）、候选与选中方向、decision 徽标（match/mismatch/review）、拒绝理由。

阶段 C：部署
1. 新增 deploy/Dockerfile（python:3.11-slim + CPU 版 paddle，模型预置进镜像或挂载卷，禁止首次请求时联网下载模型）。
2. 新增 deploy/docker-compose.yml（app + 本地 postgres/redis 供开发）。
3. 新增 deploy/.env.example、docs/部署指导.md（含华为云 ECS/RDS/Redis 开通步骤、安全组、启动命令、排障）。
4. 安全组只放 22/80/443；8000 不对公网开放；Nginx 反代到 app。
5. 部署后冒烟并附实际输出：GET /health、上传一张样张、两区域识别、RDS 有记录、Redis 有 key、重启服务后历史任务仍在。

阶段 D：交付物
- 代码：product_app.py、deploy/*、docs/部署指导.md、docs/使用文档.md
- README 增加：架构图、云上 Demo 地址、3 张截图（识别页 / RDS 数据 / CodeArts 部署日志）
- LICENSE（与主仓库一致，MIT）
- 不提交：deploy/.env、dataset/raw 原始设备照片、dataset/results 中间产物

验收标准（缺一不算完成）：
- 从公网 URL 打开页面，上传一张图片，框选两个区域，得到两侧独立预测与 decision
- 页面刷新后历史任务仍可查（来自 RDS，不是内存）
- 服务重启后历史任务不丢
- 全流程无伪造结果；review 如实显示

数字口径：
- 华为云产品只写实际接入的（RDS/Redis 必须写，MaaS/OBS 未接不写"已接入"）
- 不写"准确率提升 X%"这类无法在云上复现的数字
```

---

## 六、必须守的诚实边界

1. **单帧必 review**。赛题1 的评委看到 `review` 不会扣分，看到假 `match` 会直接质疑可信度。
2. **不把标注工具包装成产品**。Demo 页与标注页必须物理分离（不同入口、不同数据库表）。
3. **真实设备照片不进公开仓库**。SN 是设备身份信息，开源仓库只放脱敏样张或演示视频；`dataset/raw` 保持不提交。
4. **未接的服务不写"已接入"**。赛题1 明确要看 RDS/Redis，但写"用了 6 个云产品"却只有一个真接，是减分项。
5. **CodeArts 证据要真实**。截图里带时间戳的修复过程比任何描述都有效，但不能倒填。
6. **device3 不出现**。留出集一旦被用于调参，整份实验数据的可信度就没了。

---

## 七、需要你今天确认/提供的

1. **华为云账号状态**：是否已实名、是否领到赛题1 代金券、ECS/RDS/Redis 是否已开通，还是要从零开？
2. **CodeArts 智能体证据**：是否已在 CodeArts 里打开本项目开发？能否截 3 张带时间的会话图（需求理解/代码生成/修 bug）？
3. **提交格式**：赛题1 只写了开源要求与展示形式，没写作品说明页数、视频时长。请看报名页面是否有模板，有就发我。
4. **分工**：谁管云账号与部署、谁管标注与材料——两条线要并行，不能串行。

---

## 八、如果今天开不通云资源（降级预案）

按优先级砍，不按难度砍：

1. **保住**：公网可访问的 Demo 页 + RDS 落库（这两个是赛题1 硬要求）。
2. **次保**：Redis（少它可解释为"会话缓存用内存实现，云上待接"）。
3. **砍掉**：MaaS、OBS、ModelArts。
4. **兜底**：若 ECS 无法开出，用 AI 开发者空间/容器实例跑 app，并在材料里如实写部署环境；同时保留完整 `deploy/` 与部署指导，说明"可在 1 小时内复现部署"。**不要用本地截图冒充云上。**
