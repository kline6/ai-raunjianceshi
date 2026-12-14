"""缺陷跟踪系统集成适配器包。

按项目 ``CLAUDE.md`` 的「禁止 barrel 文件」规则，本 ``__init__`` 只再导出进程级 :data:`adapter_registry` 单例——生产调用方（``apps/api/src/divine_api/main.py`` 的 lifespan、``IntegrationService.sync_external``）需要导入的正是这一个属性，不必深入到更底层。其余内容（Protocol、DTO、异常、注册表类）一律从各自的具体子模块（``base.py`` / ``registry.py``）导入。
"""

from __future__ import annotations

from divine_api.integrations.registry import adapter_registry

__all__ = ["adapter_registry"]
