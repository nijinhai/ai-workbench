# 公网部署记录

部署日期为 2026-12-23（北京时间）。

## 运行地址

- 演示工作台：https://ai-workbench.xiaotaozi.online
- 健康检查：https://ai-workbench.xiaotaozi.online/healthz

## 发布配置

| 项目 | 配置 |
| --- | --- |
| 服务器 | 103.117.138.224 |
| 应用目录 | /opt/apps/ai-workbench |
| 当前版本 | releases/20261223-01 |
| current | 指向当前版本目录的软链接 |
| PM2 进程 | ai-workbench |
| 实际运行用户 | ai-workbench |
| 后端监听 | 127.0.0.1:3033 |
| 持久化会话及额度 | shared/demo-data |
| 环境配置 | shared/app.env（600 权限） |
| PM2 启动脚本 | shared/start.sh |
| 反向代理 | /etc/nginx/sites-available/ai-workbench |
| TLS | Let's Encrypt Certbot，自动续期 |

模型默认使用服务端配置的 DeepSeek Flash Live 模式；自动巡检及自动补偿默认关闭。浏览器首次进入加载独立初始种子会话。密钥不在发布产物、源码或本记录中。

## 公网验收

- HTTPS 首页、/healthz 均返回 HTTP 200，HTTP 请求自动跳转 HTTPS。
- TLS 证书正常，有效期至 2027-03-23，Certbot 定时续期已启用。
- 新浏览器会话初始实际值为 144 应有、118 已采集、101 已分析、100 有效完成、44 当前任务异常。
- 两个独立 Chromium 会话使用真实 HTTPS 访问。Cookie 为 Secure + HttpOnly。
- A 的真实 DeepSeek Flash 重新分析完成并通过校验，再进行一次 Mock 手动恢复后 A 有效完成数为 102，B 保持 100。
- A 重置后恢复初始 100 条有效结果，已消费 Live 额度保留，B 数据保持不变。
- 现有农机域名 HTTPS 返回 HTTP 200，PM2 agriculture 进程 PID 与部署前一致。

## 后续更新

在本地构建前端并打包源码及前端 dist，排除密钥、SQLite 数据、会话目录及 node_modules。上传到独立的新 releases/YYYYMMDD-NN，对新版本安装依赖，完成验证后切换 current 并重启 ai-workbench 进程。保持 shared 目录持久化。

发生数据库迁移前，先停止本应用并备份 shared/demo-data（包括注册库和会话数据库），将备份存放于 shared/backups。部署后检查 HTTPS、健康接口、新会话统计及真实任务。只有后续存在旧发布版本时，才可以通过切换 current 和重启本应用进行版本回滚；若版本涉及数据库迁移，应同时核对数据库兼容性。
