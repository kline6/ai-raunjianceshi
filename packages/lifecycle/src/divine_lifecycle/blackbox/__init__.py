"""黑盒 DOM 发现与测试引擎（ZERO 档，无需仓库，不使用 LLM）。

三个消费方共享的核心（不要把逻辑分叉到其中任何一个）：

* **Zero** — 确定性端到端：发现 → 生成 → 执行 → 证据。
* **MCP**  — 每个阶段都暴露为 ``blackbox_*`` 工具，供 IDE 代理调用。
* **LLM**  — 序列化后的发现/图 JSON 作为上下文交给模型。

直接导入模块（``from divine_lifecycle.blackbox.crawler import …``）；
本包有意不做任何再导出（不使用 barrel 导入）。
"""
