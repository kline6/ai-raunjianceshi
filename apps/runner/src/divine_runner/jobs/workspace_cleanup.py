"""``workspace_cleanup`` ARQ 任务 —— M1d-28 占位实现。

由 ``DELETE /workspaces/:id``（仅 OWNER、需 slug 打字确认）在 API 把
``workspaces.deleted_at = now()`` 打上墓碑之后入队。读操作会立即短路，
使该工作区立刻从前端消失；本任务则在后台拆除
那些重量级资源：

1. 该工作区的 MCP 服务商会话（``McpPool.purge_workspace``）
2. R2 / MinIO 中 ``workspaces/<id>/`` 下的产物二进制块
3. 子行（项目 → 测试集 → 用例 → 步骤 → 执行 → 缺陷 → ……）
4. 最后的 ``workspace.deleted`` WS 事件，便于任何监听方丢弃缓存。

目前执行体只记日志并返回一个状态 dict —— 真正的拆除逻辑
作为后续项跟踪（提交后见 issue ``M1d-28-FOLLOWUP``）。
先交付这个桩能让 API 安全入队，并保持前端所依赖的 WS 契约
稳定（``workspace.delete_initiated`` + 未来的 ``workspace.deleted``）。
"""

from __future__ import annotations

import structlog

log = structlog.get_logger(__name__)


# TODO(M1d-28-FOLLOWUP)：实现上面四个拆除阶段。执行器
# 的 ``ctx`` 上已有 McpPool + redis（见 :mod:`divine_runner.worker`），
# 也可以用同样方式挂一个产物存储句柄。在那之前，这个桩保住
# 队列契约 —— API 入队、worker 出队 + ack —— 从而让
# DoD 的 slug 打字确认流程顺利落地。
async def workspace_cleanup(ctx: dict[str, object], workspace_id: str) -> dict[str, object]:
    """尽力而为的占位实现。记录请求并返回一个桩摘要。

    参数:
        ctx: ARQ 提供的单任务上下文（与 :func:`run_test_case` 一致）。
        workspace_id: 已打墓碑的工作区行上的 cuid2 字符串。

    返回:
        摘要 dict：``{"workspace_id", "status", "stage"}``，使未来的
        执行体可以逐步增加进度上报，而无需改变
        公开的任务结果契约。
    """
    log.info(
        "runner.workspace_cleanup.received",
        workspace_id=workspace_id,
        note="executor TODO — see module docstring",
    )
    return {
        "workspace_id": workspace_id,
        "status": "QUEUED_NOOP",
        "stage": "placeholder",
    }
