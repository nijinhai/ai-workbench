# 架构说明

独立交付材料为 [两页架构设计 PDF](architecture-design.pdf)，可编辑源文件为 [HTML](architecture-design.html)。实际系统架构图见 [README](../README.md#系统架构)。

当前 MVP 使用 FastAPI、React、SQLite 和单进程 Runner。生产扩展方案包含 PostgreSQL、按业务键分区的队列、租户授权及分页聚合查询，详见 PDF。十万任务规模尚未压测。
