"""``model_catalog.json`` 中精选模型目录的加载器。

这张表是数据而非逻辑，因此以 JSON 形式放在本模块旁：
读取它的服务与提供它的路由都只管行为，
而这表随厂商的发版节奏变化，而不是跟着我们。

并不完整，也不具权威性。Code Assist 账号有权拿到它自己的
列表，``GET /workspaces/:id/llm-config/models`` 会优先读取它而不是这张表；
当没有登录可问、或询问失败时，由这张表作答。
没有条目的服务商得到一个空列表，界面回退到自由文本输入框。

有两个条目带有 JSON 无法表达的注意事项：

* ``google-vertex`` 的 id 保留 ``google/`` 发布者前缀，因为 Vertex 的
  OpenAI 兼容接口就是以这种方式给模型加命名空间的。
* ``antigravity`` 前置多个厂商且随版本变动，因此它的行是
  在读取账号自己的列表之前选择器展示的回退项。
"""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Final

from divine_core.code_assist import ANTIGRAVITY_PROVIDER, CODE_ASSIST_PROVIDER
from divine_core.llm_credentials import CHATGPT_PROVIDER

_CATALOG_FILE: Final = "model_catalog.json"


def _load() -> dict[str, list[dict[str, object]]]:
    raw = (files(__package__) / _CATALOG_FILE).read_text(encoding="utf-8")
    parsed: dict[str, list[dict[str, object]]] = json.loads(raw)
    # JSON 里把登录服务商的键写明了。若改动常量而不改
    # 文件，那些行将不可达、选择器会静默变空，
    # 因此两者在 import 时互相校验。
    for provider in (CHATGPT_PROVIDER, CODE_ASSIST_PROVIDER, ANTIGRAVITY_PROVIDER):
        if provider not in parsed:
            raise RuntimeError(f"{_CATALOG_FILE} has no entry for provider {provider!r}")
    return parsed


#: 服务商键 -> 为其提供的模型，按选择器展示顺序排列。
MODEL_CATALOG: Final[dict[str, list[dict[str, object]]]] = _load()
