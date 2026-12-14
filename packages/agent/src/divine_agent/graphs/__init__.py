"""4 种代理模式的 LangGraph 状态机（M3-4，docs/AI_AGENT.md §4）。

generation → execution → diagnosis → conversation。每个模块暴露一个
``build_*_graph(provider, ...)`` 工厂，返回编译好的 LangGraph，可对任意
:class:`divine_agent.providers.base.LLMProvider` 运行（测试里用 mock，
CLOUD/LOCAL 用 LiteLLM）。``langgraph`` 在各 builder 内部惰性导入，
使 ZERO 层级永远不会加载它。
"""
