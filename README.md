# AI 数据采集与分析工作台

观测台是一个可操作的全栈 MVP，用于追踪品牌与产品在 AI 回答中的提及、推荐和数据交付质量。使用题目提供的虚构数据，平台名称仅作维度标签。采集使用离线回放，支持兼容 OpenAI API 的真实模型分析。

[在线体验](https://ai-workbench.xiaotaozi.online) · [两页架构设计 PDF](docs/architecture-design.pdf) · [笔试交付核对](docs/acceptance.md)

Demo 视频尚未提供。建议按下方体验路径录制 5–7 分钟浏览器操作视频。

## 系统预览

![数据总览](docs/images/overview.png)

<details><summary>任务详情与证据对照</summary>

![任务详情](docs/images/task-detail.png)
</details>

<details><summary>巡检执行报告</summary>

![巡检报告](docs/images/audit.png)
</details>

## 核心功能

- 一键导入种子数据，校验关联与重复导入。
- 按品牌、资产、平台和日期查询总览及任务，查看生产阶段缺口。
- 查看任务执行、原始回答、分析版本、证据校验与业务有效性。
- 异步 Mock / Live 重新分析，保存失败原因及历史结果。
- 独立巡检、历史报告、手动恢复和可选自动补偿，核对历史报表。

## 系统架构

```mermaid
flowchart LR
  Web[React 工作台] <--> API[FastAPI API]
  API <--> DAL[数据访问层]
  DAL <--> DB[(SQLite 会话数据库)]
  Seed[Seed JSON] --> Import[校验与导入]
  Import --> DAL
  API --> Queue[持久化作业队列]
  Queue --> Runner[Runner / 租约]
  Runner --> Collector[Connector 配置与离线 Collector]
  Collector --> DAL
  Runner --> Analysis[Mock / Live 分析]
  Analysis --> LLM[兼容 OpenAI API 的模型]
  Analysis --> Check[结构与证据校验]
  Check --> DAL
  Runner --> DAL
  API --> Audit[巡检与报告]
  Audit --> DAL
  API --> Recovery[恢复派发]
  Recovery --> Queue
  Audit -.发现记录.-> Recovery
  API --> Metrics[指标聚合]
  Metrics --> DAL
```

React 展示与操作通过 FastAPI 调用服务。数据访问层管理 SQLite 表和事务，Runner 从作业表领取任务。巡检更新发现记录，恢复派发须独立触发。模型结果由后端校验后持久化。Live 模型仅在 Live 模式调用。

### 技术选型与取舍

- React + Vite 便于构建筛选、表格和详情交互。
- FastAPI 提供类型化接口，单进程后台 Runner 适合本次演示。
- SQLite 提供持久化、事务和唯一约束，便于本地复现。单写入限制使其不适合作为大规模多实例队列。
- 扩展到每日十万任务、生产认证和租户授权的设计见 [架构说明](docs/architecture-design.pdf)。

## 本地快速启动

需要 Python 3.11+、Node.js 20+。在项目根目录执行

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
set -a
source .env
set +a
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

另开终端启动前端

```bash
cd frontend
npm ci
npm run dev
```

打开 http://127.0.0.1:5173 。API 文档位于 http://127.0.0.1:8000/docs 。Windows 可使用 PowerShell 激活虚拟环境，并自行加载环境变量。

默认演示会话首次访问时创建并导入种子数据。数据库建表和版本迁移位于 `backend/db.py` 的 `init()`，会话模板由 `backend/session.py` 创建。已有旧版数据库迁移前会生成备份。应用启动时不重新分析历史数据。

同源构建可在 `frontend` 下执行 `npm run build`，再由 FastAPI 提供静态页面。演示调度使用单个 Uvicorn 进程。

## 环境变量与模型模式

配置示例见 [`.env.example`](.env.example)。应用读取进程环境变量，不自动加载 `.env`。请勿提交密钥。

| 变量 | 用途 |
| --- | --- |
| `ANALYSIS_MODE` | 默认模式，`mock` 或 `live` |
| `LLM_BASE_URL` | 兼容 OpenAI API 的服务根地址 |
| `LLM_API_KEY` | 服务密钥，仅服务端使用 |
| `LLM_MODEL` | 服务商提供的模型标识 |
| `DEMO_DATA_DIR` | 会话数据库及注册库目录 |
| `DEMO_SECURE_COOKIE` | HTTPS 部署时设为 1 |
| `DEMO_SESSION_LIVE_LIMIT` / `DEMO_DAILY_LIVE_LIMIT` | 会话及全局每日调用预算 |
| `AUDIT_INTERVAL_SECONDS` / `AUTO_COMPENSATE_INTERVAL_SECONDS` | 开启自动化后的调度间隔 |

Mock 从原始回答按规则生成结果。Live 将目标、问题、原文与来源发送给模型，独立校验返回内容。界面区分 Seed Mock、Mock 和 Live。Live 失败保留失败记录，不自动降级。可在页面顶部切换模式，Live 需要服务端配置完整。

## 业务规则

- 业务键为 `asset_id|platform|business_date`。执行尝试、采集记录和分析版本分别保存。
- 执行完成不代表业务有效。有效结果须通过结构、任务关联、证据原文及引用来源校验。每个业务键最多计一次有效完成。
- 完成率为有效任务数除以应有任务数。提及率、推荐率分别为有效样本中提及、推荐的比例。筛选范围由后端统一聚合。
- 巡检核对 T+2 12:00 交付窗口、失败、超时、重复投递、证据及历史快照。正常重试不计重复异常。
- 巡检只记录发现。手动恢复或自动补偿另行入队，使用已有原文重新分析或离线样本补采。活动作业唯一约束、租约校验及事务写入防止过期提交。
- 首页节点按业务键统计，详情保留执行与采集的关联。历史种子缺少执行关联时保持为空。

## 在线体验

1. 查看总览，按品牌、平台或日期筛选。初始数据包含 144 个应有任务。
2. 打开任务详情，对照原文与分析结果。选择有原文的任务发起重新分析，观察状态与历史版本。
3. 在「巡检与恢复」运行巡检，查看报告和待处理异常。重复运行可查看无新增提示。
4. 选择一条可恢复异常执行补采或重新分析，刷新查看恢复记录。批量恢复可使用 Mock 模式以节省 Live 额度。
5. 顶部「恢复初始数据」重置当前会话业务数据。自动巡检与自动补偿默认关闭，Live 已用额度保留。

浏览器使用独立匿名会话数据库。公网入口设置请求、提交及 Live 预算限制。会话隔离不提供生产级身份认证。

## 笔试 P0 完成情况

| 要求 | 实现 |
| --- | --- |
| 数据接入 | 一键导入、约束、迁移、离线补采 |
| 总览 | 筛选、完成率、异常任务数、平台对比 |
| 任务 | 列表、详情、执行历史与证据 |
| AI | Mock / Live、六字段输出与确定性校验 |
| 巡检恢复 | 缺失、失败、超时、重复、证据及报表核对，手动与自动恢复 |
| API 可靠性 | 持久化队列、幂等、租约、失败记录 |

逐项验证及限制见 [交付核对](docs/acceptance.md)。

## 测试与验证

```bash
python -m pytest tests -q
cd frontend && npm run build
```

最近一次运行 41 项自动化测试通过，前端构建通过。已使用 Chromium 验证线上巡检、报告刷新及会话隔离，并完成 DeepSeek Flash Live 调用验证。历史验证记录见 [演示验收](docs/demo-validation.md)。

## AI 辅助开发

项目采用 ChatGPT 和 Codex 协同开发。提交者参与业务理解、需求边界、产品设计、方案讨论和运行反馈判断，推动统计口径、有效性规则与巡检恢复边界调整。代码实现和代码级检查主要由 AI 辅助完成，未进行逐行人工代码审查。自动化与浏览器验证由工具执行，提交者通过运行反馈参与判断。

## 已知限制

- 平台采集使用离线回放，未接入真实第三方 AI 平台。
- 当前使用匿名演示会话，生产级 OIDC、角色授权及租户权限尚未实现。
- 使用单进程调度和 SQLite，尚未完成每日十万任务的负载验证。
- 没有独立 Demo 视频链接。生产部署与维护信息见 [公网部署记录](docs/public-deployment.md)。
