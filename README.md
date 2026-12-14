# Divine · AI 软件测试平台

Divine 把需求、测试用例、执行记录和缺陷放在同一个项目里。测试人员可以先手动编写和执行用例，再按需接入模型辅助生成测试步骤，或交给执行器运行自动化任务。

[安装与部署](docs/DEPLOYMENT.md) · [使用示例](examples/) · [问题反馈](https://github.com/kline6/ai-raunjianceshi/issues) · [安全报告](SECURITY.md)

## 从一条用例开始

以登录页为例，创建项目并写下“密码错误时应保留账号并显示提示”。为用例添加前置条件、操作步骤和预期结果，执行后记录实际表现。若结果与预期不同，可把失败步骤和脱敏截图附在缺陷中，供修复后复测。

| 任务 | 从哪里开始 |
| --- | --- |
| 手动测试和用例管理 | [测试方法](docs/TESTING_APPROACHES.md) |
| 自动执行浏览器操作 | [黑盒界面测试](docs/BLACKBOX_UI_TESTING.md) |
| 让模型参与测试 | [AI 代理](docs/AI_AGENT.md)和[能力配置](docs/CAPABILITY_TIERS.md) |
| 对接其他工具 | [API](docs/API.md) 和 [MCP 插件](docs/MCP_PLUGINS.md) |

## 从源码运行

准备 Git、Node.js 20+ 和带 Compose v2 或更高版本的 Docker。以下命令用于首次本机部署，不需要模型密钥。

```bash
git clone https://github.com/kline6/ai-raunjianceshi.git
cd ai-raunjianceshi
node scripts/init-local-env.mjs
docker compose --env-file .env -f infra/docker/docker-compose.yml --profile zero up -d --build
```

访问 [本机控制台](http://localhost:3000)，使用本地 `.env` 中的 `DIVINE_SUPERADMIN_EMAIL` 和 `DIVINE_SUPERADMIN_PASSWORD` 登录。已有数据库不会重置管理员。启动异常请查看[部署检查](docs/DEPLOYMENT.md)和[排障指南](docs/TROUBLESHOOTING.md)。

## 开发与许可

前端在 [apps/web](apps/web/)，API 和执行器分别在 [apps/api](apps/api/) 与 [apps/runner](apps/runner/)。修改前可先了解[系统架构](docs/ARCHITECTURE.md)和[贡献流程](CONTRIBUTING.md)。

项目采用 [Apache License 2.0](LICENSE)。保留 Suitest、Divine、Kline 及贡献者署名，详见 [NOTICE](NOTICE)。感谢 FastAPI、SQLAlchemy、Playwright、LangGraph 和 Model Context Protocol 等开源项目。
