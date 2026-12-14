"""执行器侧的依赖注入辅助。

执行器刻意不引入厚重的 DI 容器 —— 每个协作者都在
:func:`divine_runner.worker.startup` 内惰性构建，并存放到任务收到的 ARQ
``ctx`` dict 上。本模块为编排层与 handler 钩子会用到的协作者暴露
纯构造函数。测试可以通过导入下面的工厂在隔离环境中构建同样的
协作者；ARQ 的 ``startup`` 钩子则用真实的 settings + redis + engine
调用它们。

目前唯一通过 DI 暴露的接口是 M1d-10 的
:func:`build_defect_auto_filer` 工厂 —— 其他所有协作者
（``McpInvoker``、``McpRegistry``、``McpPool``）仍在
``worker.py`` 里内联构建。M2 会把它们也收进本模块，使 worker 文件
保持为薄薄的一层接线。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from divine_api.services.defect_auto_filer import (
    DefectAutoFiler,
    DefectCategorizer,
    build_llm_diagnoser,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_api.services.defect_auto_filer import _ArqEnqueueCapable, _PublishCapable


def build_defect_auto_filer(
    *,
    session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    publisher: _PublishCapable | None,
    arq_pool: _ArqEnqueueCapable | None,
    categorizer: DefectCategorizer | None = None,
    enable_llm_diagnosis: bool = True,
) -> DefectAutoFiler:
    """构造一个可直接服务执行器钩子的 :class:`DefectAutoFiler`。

    ``categorizer`` 默认是一个新建的 :class:`DefectCategorizer` 实例 ——
    正则表是模块级常量，因此多个实例共享底层模式，
    构建开销基本为零。

    ``enable_llm_diagnosis``（默认 True，M3-11）接通 LLM 诊断器。它会
    自我门禁：没有活跃 ``LLMConfig`` 的工作区会自动回退到正则分桶，
    因此在 ZERO 部署中保持开启是安全的。

    工厂把 ``arq_pool`` + ``publisher`` 接收为 :class:`Protocol`
    接口（不使用具体的 redis / arq 类型），使单元测试无需实例化真实
    客户端即可传入 recorder 桩。
    """
    return DefectAutoFiler(
        session_factory=session_factory,
        publisher=publisher,
        arq_pool=arq_pool,
        categorizer=categorizer or DefectCategorizer(),
        diagnoser=build_llm_diagnoser() if enable_llm_diagnosis else None,
    )
