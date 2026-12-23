# 运行与演示指南

## 本地运行

基础安装和启动命令见 [README](../README.md#本地快速启动)。默认演示会话首次访问会创建并导入种子数据。数据库初始化及迁移位于 [db.py](../backend/db.py) 的 init()。

开发模式前端访问 http://127.0.0.1:5173，API 文档访问 http://127.0.0.1:8000/docs。同源运行可在 frontend 执行 npm run build，再启动 FastAPI 并打开 8000 端口。演示使用单个 Uvicorn 进程。

## Mock 与 Live 配置

配置示例见 [`.env.example`](../.env.example)。应用读取进程环境变量，不自动加载 `.env`。请勿提交密钥。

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


## 数据可信性与校验

模型使用目标品牌、产品、问题、原始回答与来源作为分析输入。输出包含 summary、brand_mentioned、recommended、evidence_text、citation_urls、risk_flags。后端独立校验字段类型、业务关联、证据原文及允许引用来源。语义正确性仍需人工抽样复核。详见 [业务案例一](design-decisions.md#1-案例一执行成功不等于有效交付)。

## 演示操作路径

在线地址 https://ai-workbench.xiaotaozi.online

建议按以下顺序操作。

| 环节 | 操作 | 建议时间 |
| --- | --- | ---: |
| 初始数据 | 打开工作台或恢复初始数据，查看生产链路及完成率 | 40 秒 |
| 筛选指标 | 按品牌、平台及日期筛选，点击节点查看任务 | 40 秒 |
| 任务溯源 | 进入详情，对照原始回答、结构化分析、证据和执行历史 | 60 秒 |
| Live 分析 | 选择已有原文的任务，使用 Live 执行分析并查看异步状态、校验及历史版本 | 60 秒 |
| 巡检 | 运行巡检，解释缺失、证据不一致等至少两种异常 | 60 秒 |
| 恢复 | 选择单项补采或重新分析，重检并刷新，确认结果持久化 | 60 秒 |
| 自动补偿 | 可切换 Mock，开启自动补偿，观察独立派发与恢复 | 30 秒 |

每个浏览器演示会话使用独立数据库，默认关闭自动巡检和自动补偿。恢复初始数据会重置业务记录，已用 Live 额度保留。

## 测试命令

在项目根目录执行

```bash
python -m pytest tests -q
cd frontend && npm run build
```

[验收与测试记录](demo-validation.md)
