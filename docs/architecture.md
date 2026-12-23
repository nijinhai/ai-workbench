# 系统架构与模块职责

## 系统概述

观测台持续追踪品牌及产品在模拟 AI 平台回答中的表现。业务目标为数据接入、任务状态、AI 结构化分析、证据溯源、指标展示和异常恢复的端到端闭环。原始采集来自离线数据，可选 Live 模式调用真实模型分析。

## 系统架构图

```mermaid
flowchart LR
  Web[React 工作台] <--> API[FastAPI API]
  API <--> DAL[数据访问层]
  DAL <--> DB[(SQLite 会话数据库)]
  Seed[Seed JSON] --> Import[校验与导入]
  Import --> DAL
  API --> Queue[持久化作业队列]
  Queue <--> DAL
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

## 技术选型与取舍

- React + Vite 便于构建筛选、表格和详情交互。
- FastAPI 提供类型化接口，单进程后台 Runner 适合本次演示。
- SQLite 提供持久化、事务和唯一约束，便于本地复现。单写入限制使其不适合作为大规模多实例队列。
- 扩展到每日十万任务、生产认证和租户授权的设计见 [架构说明](architecture-design.pdf)。


## 模块划分与职责

| 模块 | 当前实现 |
| --- | --- |
| Connector / Collector | [collector.py](../backend/collector.py) 使用离线恢复样本模拟采集，来源配置保存在数据库 |
| Data Access Layer | [db.py](../backend/db.py) 建表、初始化迁移、主外键校验和事务，[seed.py](../backend/seed.py) 导入 |
| Task Scheduler / Runner | [worker.py](../backend/worker.py) 持久化作业、租约、异步执行、重试及写入保护 |
| Analysis / Audit | [analysis.py](../backend/analysis.py)、[domain.py](../backend/domain.py)、[audit.py](../backend/audit.py) 负责语义分析、校验、巡检和恢复派发 |
| Web / API | [main.py](../backend/main.py) 提供查询、聚合及任务接口，[frontend](../frontend) 提供工作台交互 |
| 演示会话 | [session.py](../backend/session.py) 建立独立数据库、重置代际及模型额度限制 |

## 数据模型与关联关系

原始数据为 [seed_all.json](../data/seed_all.json)，包含 3 个品牌、9 个产品、3 个平台、4 个业务日期及 144 个预期任务。

```mermaid
erDiagram
  ASSETS ||--o{ INTENTS : has
  ASSETS ||--o{ EXPECTED_TASKS : monitors
  CONNECTORS ||--o{ EXPECTED_TASKS : platform
  INTENTS ||--o{ EXPECTED_TASKS : question
  EXPECTED_TASKS ||--o{ JOBS : schedules
  EXPECTED_TASKS ||--o{ TASK_ATTEMPTS : attempts
  JOBS o|--o{ TASK_ATTEMPTS : claims
  EXPECTED_TASKS ||--o{ COLLECTION_RECORDS : captures
  EXPECTED_TASKS ||--o{ ANALYSIS_RESULTS : results
  COLLECTION_RECORDS ||--o{ ANALYSIS_RESULTS : evidence
  TASK_ATTEMPTS o|--o{ COLLECTION_RECORDS : produces
  TASK_ATTEMPTS o|--o{ ANALYSIS_RESULTS : produces
  EXPECTED_TASKS ||--o| RECOVERY_FIXTURES : replay
  AUDIT_RUNS ||--o{ AUDIT_FINDINGS : discovers
  AUDIT_RUNS ||--o| AUDIT_RUN_REPORTS : reports
```

预期任务使用业务键及资产、平台、业务日期的组合唯一约束。分析结果通过 capture_id 与 task_key 关联原始回答。历史采集与执行关联缺失时允许为空。作业表支持每个业务键最多一个活动作业。历史聚合快照及修正分别保存在 metric_snapshots 和 snapshot_corrections，巡检报告保留发现记录及每次执行快照。

具体状态与指标计算见 [业务设计决策与统计口径](design-decisions.md#4-统计口径)。

## 生产环境扩展

[两页架构设计 PDF](architecture-design.pdf) 涵盖每日十万任务容量估算、API 认证与权限、租户隔离及 T+2 补偿设计。可编辑源文件为 [HTML](architecture-design.html)。
