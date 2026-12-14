"""LLM 服务商层（M3-1）。LiteLLM 路由 + 确定性 mock。

直接导入子模块（按 CLAUDE.md §2.2 不写 barrel 再导出）。
``litellm`` 在 :mod:`litellm_router` 内部惰性导入，使 ZERO 层级与
测试套件在模块导入时永远不会拉入这个重依赖。
"""
