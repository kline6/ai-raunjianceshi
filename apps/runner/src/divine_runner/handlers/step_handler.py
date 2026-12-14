"""``on_run_step_failed`` —— 执行器步骤失败事件 handler（M1d-10）。

编排层（``divine_runner.jobs.run_test_case.run_test_case``）对每个上报
:attr:`~divine_shared.domain.enums.StepOutcome.FAIL` 的步骤
调用一次 :func:`on_run_step_failed`。该 handler 把失败
分派给 :class:`~divine_api.services.defect_auto_filer.DefectAutoFiler`，
由它对失败归类（对 stderr/stdout/断言消息跑正则），
以 ``created_by='system'`` 插入缺陷，经 ``uq_defects_auto_dedup``
部分唯一索引去重，再入队下游的通知 /
issue-tracker ARQ 任务。

失败语义：自动归集器抛出的任何异常都在这里被捕获并
记录 —— 即使缺陷流水线降级，执行器编排层也必须
继续把整次执行跑完（执行记录才是唯一事实来源；
缺陷只是一层附加信息）。该契约在
``apps/runner/tests/test_step_handler_hook.py`` 中有覆盖测试。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

if TYPE_CHECKING:
    from divine_api.services.defect_auto_filer import DefectAutoFiler
    from divine_db.models.run import RunStep

log = structlog.get_logger(__name__)


async def on_run_step_failed(
    *,
    auto_filer: DefectAutoFiler | None,
    run_step: RunStep,
) -> None:
    """把 FAIL 结果分派给自动归集器；吞掉一切错误。

    参数:
        auto_filer: 要调用的归集器。可为可选，以便执行器在 API 侧服务不可达
            的环境里传入 ``None``（例如为跑单元测试而单独部署执行器时）。
            为 ``None`` 时该 handler 是 no-op
            外加一条 debug 日志。
        run_step: 已持久化的 ``run_steps`` 行，其 ``outcome`` 为 FAIL。
            handler 只消费 ``id``；自动归集器会在自己的会话里重新加载
            整行，这样我们就不用跨事件循环边界偷传
            跨协程的 ORM 对象。

    返回:
        永远返回 ``None``。副作用（写 DB + redis 发布 + ARQ
        入队）都发生在自动归集器内部。我们刻意不返回插入的
        :class:`Defect`，因为执行器用不上它 ——
        下游消费方通过 ``defect.created`` WS 事件订阅。
    """
    if auto_filer is None:
        log.debug("runner.step.fail.no_auto_filer", run_step_id=run_step.id)
        return
    try:
        defect = await auto_filer.file_for_failed_step(run_step.id)
        if defect is None:
            log.debug(
                "runner.step.fail.no_defect_filed",
                run_step_id=run_step.id,
                reason="dedup_or_missing_row",
            )
            return
        log.info(
            "runner.step.fail.defect_filed",
            run_step_id=run_step.id,
            defect_id=defect.id,
            severity=defect.severity.value,
            kind=defect.agent_diagnosis_kind.value,
        )
    except Exception as exc:  # pragma: no cover —— 防御性代码；自动归集器也会捕获
        log.warning(
            "runner.step.fail.auto_filer_error",
            run_step_id=run_step.id,
            error=str(exc),
        )
