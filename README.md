# AI 数据采集与分析工作台

AI 全栈开发工程师（偏后端）实战笔试 · 倪金海

观测台通过离线数据回放、AI 结构化分析、证据校验及异常恢复，实现品牌与产品监测的数据交付闭环。

## 在线体验

- [在线 Demo](https://ai-workbench.xiaotaozi.online)
- [演示视频 MP4（3 分 40 秒）](https://github.com/nijinhai/ai-workbench/releases/download/demo/ai-workbench-demo-complete.mp4)
- [本地运行指南](#本地快速启动) · [环境变量及模式配置](docs/operation-guide.md#mock-与-live-配置)

## 笔试要求与交付索引

### 1. 任务背景与最终目标

- [系统概述与业务目标](docs/architecture.md#系统概述)

### 2. 推荐系统流程与考察范围

- [系统架构图](docs/architecture.md#系统架构图)
- [模块划分与职责](docs/architecture.md#模块划分与职责)
- [技术选型与取舍](docs/architecture.md#技术选型与取舍)

### 3. 测试数据与业务规则

- [数据模型与关联关系](docs/architecture.md#数据模型与关联关系)
- [四种业务状态与统计口径](docs/design-decisions.md#4-统计口径)
- [原始 Seed 数据](data/seed_all.json)

### 4. 必须完成的开发功能（P0）

六项 P0 功能均有对应实现与验证记录，见 [逐项验收](docs/acceptance.md#p0-功能验收)。

| 原题模块 | 实现入口 |
| --- | --- |
| A. 数据接入 / 后端 | [数据初始化与迁移](backend/db.py)、[导入](backend/seed.py) |
| B. 前端总览 | [工作台](frontend/src/main.jsx)、[指标聚合 API](backend/main.py) |
| C. 任务列表与详情 | [工作台](frontend/src/main.jsx)、[任务查询 API](backend/main.py) |
| D. AI 分析能力 | [分析服务](backend/analysis.py)、[结果校验](backend/domain.py) |
| E. 巡检与异常修复 | [巡检与恢复](backend/audit.py)、[离线补采](backend/collector.py) |
| F. API 与可靠性 | [API](backend/main.py)、[持久化任务执行](backend/worker.py) |

### 5. AI 能力与工程边界

- [Mock / Live 模式及配置](docs/operation-guide.md#mock-与-live-配置)
- [数据可信性与校验机制](docs/operation-guide.md#数据可信性与校验)
- [AI 辅助开发说明](docs/design-decisions.md#5-ai-工具参与说明)

系统默认提供无需密钥的 Mock 模式。Live 已验证真实模型调用，后端独立校验结构、原文证据与引用。项目通过 ChatGPT 和 Codex 协同开发，本人参与业务分析、产品设计和实际运行反馈判断。代码级检查及自动化测试主要由 AI 辅助完成，尚未进行逐行人工代码审查。

### 6. 建议的 Demo 展示顺序（5–7 分钟）

- [真实浏览器操作录屏及发布说明](https://github.com/nijinhai/ai-workbench/releases/tag/demo)
- [演示操作路径及时间分配](docs/operation-guide.md#演示操作路径)

### 7. 简短设计说明（最多 2 页）

- [架构设计说明 PDF（两页）](docs/architecture-design.pdf)
  - 第 1 页涵盖系统架构、每日十万任务扩展及并发容量估算。
  - 第 2 页涵盖 API 认证授权、租户与版本设计、T+2 核对及幂等补偿。

### 8. 提交材料与评价方式

- [本地运行及环境变量配置](docs/operation-guide.md)
- [已完成事项与已知限制](docs/acceptance.md)
- [自动化测试与演示验证记录](docs/demo-validation.md)

已通过 41 项自动化测试及前端构建。生产级身份认证、租户权限隔离、真实平台采集及十万任务规模压测仍在扩展范围。

## 本地快速启动

需要 Python 3.11+、Node.js 20+。克隆仓库后，在项目根目录执行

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

另开终端执行

```bash
cd frontend
npm ci
npm run dev
```

打开 [本地工作台](http://127.0.0.1:5173)。首次访问自动初始化演示数据。默认 Mock 无需密钥，通过 [环境变量](.env.example) 配置 Live。API 文档位于 [Swagger UI](http://127.0.0.1:8000/docs)。

## 补充材料

- [业务设计决策与三个实际案例](docs/design-decisions.md)
