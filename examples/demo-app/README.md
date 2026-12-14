# Brewly —— Divine 演示靶标

30 秒演示（`make demo`）用的小型咖啡店下单应用。它是一个
**夹具，不是产品**：状态在内存里、没有认证、种子数据确定。

| 文件 | 用途 |
|------|---------|
| `app.py` | FastAPI 应用 —— 菜单、下单、库存校验、批量折扣、静态 UI |
| `static/index.html` | 店面 UI（FE_WEB 演示用例用到的下单流程） |
| `PRD.md` | 作为 AI 生成输入的产品需求文档 |
| `suite.json` | 提交进仓库的 AI 生成产物 —— `demo-seed` 导入的那个测试集 |
| `Dockerfile` | `demo-app` compose 服务的镜像 |

## 独立运行

```bash
docker build -t brewly . && docker run -p 8089:8089 brewly
# UI:      http://localhost:8089
# OpenAPI: http://localhost:8089/openapi.json
```

## 测试

```bash
PYTHONPATH=. uvx --with fastapi --with httpx pytest test_app.py
```

Divine 白盒生命周期（保持常规的 `divine-output/backend`
结构）：

```bash
divine test --config divine.whitebox.config.json
```

生成的策略、计划、原生 `TCxxx` 测试源码、结果、TCM 镜像、
报告与归一化覆盖率，都复用与黑盒、灰盒执行相同的输出与发布流水线。

## 确定性

`POST /api/reset` 会恢复种子数据（4 个商品，每个库存 10），因此演示执行
可重复。
