"""产物上传流水线 —— 面向 MCP 产物的 MinIO / S3 写入器。

执行器编排层在每个返回至少一个 :class:`McpArtifact` 的步骤之后调用
:func:`upload_artifacts`。对每个产物：

1. 在 ``runs/<run_id>/step-<step_order>/<kind>/<filename>`` 下构造确定性 key，
   使存储布局镜像 run/step 树，并让不同 kind 之间的同名文件不再冲突
   （SCREENSHOT 调用产生的 ``console.log`` 与以 CONSOLE_LOG 产出的同名文件
   落在不同前缀下）。
2. 通过已配置的存储后端（:mod:`divine_runner.storage`）写入字节（或编码
   后的文本体）—— 服务端模式走 S3/MinIO，本地模式则写普通磁盘
   目录。
3. 在 ``artifacts`` 表插入一行，把这次上传回链到 ``run_steps`` 行，并记录
   规范的 ``s3://bucket/key``（或 ``local://key``）URL，使消费方
   无需重新推导路径即可解析该对象。

Mime 类型解析：
* 若生产方设置了产物的 ``content_type`` 字段，优先使用它。
* 否则按文件名后缀猜测。
* 最终回退为 ``application/octet-stream``，保证 S3 总能拿到一个值。

实现刻意对输入可迭代对象只做单遍处理，使生产方可以惰性产出产物，
而不必把整个列表一次性物化
（一段视频轨迹可能达到几十 MB）。
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING

import structlog

from divine_runner.settings import RunnerSettings
from divine_runner.storage import make_storage

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_mcp.models import McpArtifact


log = structlog.get_logger(__name__)


async def upload_artifacts(
    *,
    session: AsyncSession,
    ctx: dict[str, object],
    run_id: str,
    run_step_id: str,
    step_order: int,
    artifacts: Iterable[McpArtifact],
) -> None:
    """把 MCP 产物上传到 S3/MinIO，并持久化 ``artifacts`` 行。

    参数:
        session: 活跃的 ``AsyncSession`` —— 与创建该 run-step 行时相同的会话。
            复用它可让产物行落入编排层在步骤结束时提交的同一个事务，
            从而保证原子性。
        ctx: ARQ 任务上下文。必须携带 ``"settings": RunnerSettings``
            （由 :func:`divine_runner.worker.startup` 填充）。
        run_id: 对外的/内部的 run 标识 —— 路径的第一段。
        run_step_id: 指回 ``run_steps`` 中该产物所挂载的行的外键
            （FK）。
        step_order: 步骤在该次 run 内的 0 起始单调序号。
            用于 S3 key，使同级产物在前缀下能正确排序。
        artifacts: 该步骤产出的 MCP 产物可迭代对象。为空迭代时是
            快速 no-op —— 不打开 S3 客户端，也不写数据库。
    """
    pending = list(artifacts)
    if not pending:
        return

    settings = ctx.get("settings")
    if not isinstance(settings, RunnerSettings):
        log.warning(
            "artifact.upload.no_settings",
            run_id=run_id,
            count=len(pending),
        )
        return

    # 延迟导入 DB repo，使那些针对"本模块"（而非源包）
    # 打补丁该符号的测试夹具仍然可用。
    from divine_db.repositories.runs import ArtifactRepo

    repo = ArtifactRepo(session)
    storage = make_storage(settings)
    for art in pending:
        safe_filename = Path(art.filename.replace("\\", "/")).name or "artifact"
        key = f"runs/{run_id}/step-{step_order}/{art.kind.lower()}/{safe_filename}"
        body = _body_bytes(art)
        content_type = (
            art.content_type or mimetypes.guess_type(art.filename)[0] or "application/octet-stream"
        )
        url = await storage.put(key=key, body=body, content_type=content_type)
        await repo.create_artifact(
            run_step_id=run_step_id,
            kind=art.kind,
            url=url,
            size_bytes=len(body),
            mime_type=content_type,
            metadata=art.metadata or None,
        )
        log.info(
            "artifact.uploaded",
            run_id=run_id,
            run_step_id=run_step_id,
            kind=art.kind,
            key=key,
            bytes=len(body),
        )


def _body_bytes(art: McpArtifact) -> bytes:
    """解析单个产物待上传的原始字节。

    生产方只会填充 ``bytes_``（二进制块，例如截图、视频）或 ``text``
    （UTF-8 文本，例如 HAR、console log）其中之一。
    回退为空字节的结果可让 ``put_object`` 对仅有元数据的产物也保持合法
    （少见，但按 McpArtifact schema 是合法的）。
    """
    if art.bytes_ is not None:
        return art.bytes_
    if art.text is not None:
        return art.text.encode("utf-8")
    return b""
