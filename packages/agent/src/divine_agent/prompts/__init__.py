"""带版本的代理 prompt（M3-5）。

Prompt 文本放在本包旁的 ``v{N}/{name}.md`` 文件里。加载器
计算 ``sha256(content)``，API 层再与 ``prompt_versions`` 表对账，
使一次生成/诊断运行能准确记录它由哪份 prompt 产出。
就地编辑 prompt 属于漂移错误 —— 应当升版本。
"""
