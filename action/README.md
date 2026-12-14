# Divine GitHub Action

在 CI 里运行 Divine 的 E2E/API 测试，并把通过/失败结果 —— 附带每个失败用例的
失败摘录 —— 作为一条会自我更新的评论发到 pull request 上。这条评论靠一个隐藏
标记做 **upsert**，所以重跑会编辑同一条评论，而不是刷出一堆新评论。作业的退出
码驱动合并门禁。

## 用法

```yaml
name: divine
on: pull_request
permissions:
  pull-requests: write   # required for the PR comment
jobs:
  e2e:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: npm ci && npm run start &   # your app — your responsibility
      - run: npx wait-on http://localhost:3000
      - uses: kline/divine-action@v1
        with:
          api-url: ${{ vars.DIVINE_API_URL }}
          api-key: ${{ secrets.DIVINE_API_KEY }}
```

## 输入

| 输入     | 默认值                | 说明                                          |
|-----------|------------------------|------------------------------------------------------|
| `config`  | `divine.config.json`  | Divine 配置文件的路径。                          |
| `api-url` | `""`                   | Divine 服务器 URL。留空 = 纯 CI，不用服务器。      |
| `api-key` | `""`                   | Divine API key（存为 secret）。                 |

## 退出码（合并门禁）

`0` = 全部测试通过 · `1` = 有测试失败（阻塞合并）· `2` = 基础设施
错误（测试开始之前 setup/config 就失败了）。

## 说明

- 必须有 `permissions: pull-requests: write` —— 内置的 `GITHUB_TOKEN`
  需要它才能发/更新评论。
- 启动并让你的应用就绪（`npm run start &` + `wait-on`）是你自己的
  责任；本动作只跑测试并出报告。
- 纯 CI 模式（没有 `api-url`）下不会链接证据视频 —— 评论
  仍会渲染通过/失败表与失败摘录。
- 跨仓库引用需要一个独立的公开仓库（`kline/divine-action`）存放
  `action.yml` 的副本；本目录是事实来源。
