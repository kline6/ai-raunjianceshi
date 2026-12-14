"""集成仓储。

M1d-19 增加了写入面（``create`` / ``update`` / ``delete`` 以及
「首次连接翻转」辅助方法 :meth:`enable_bundled_mcp_for_kind`）。
``secrets_encrypted`` 列是 ``EncryptedBytes`` SQLAlchemy 类型，
在绑定时透明 AES-GCM 加密、加载时解密 —— 仓储
调用方始终传普通 ``str``（已 JSON 序列化的密钥 blob）。

"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel
from sqlalchemy import select, update
from divine_db.models.integration import Integration
from divine_db.models.mcp_provider import McpProvider
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import IntegrationKind

if TYPE_CHECKING:
    from collections.abc import Sequence

# 问题跟踪 / 通知器 IntegrationKind → 内置 MCP 服务商名的映射。
# 某工作区内某种类型的首次成功创建，会把该内置
# ``mcp_providers`` 行的 ``enabled`` 从 false 翻成 true（见
# ``packages/db/alembic/versions/20260530_0023_m1d_08_seed_bundled_jirac_and_github_mcp.py``）。
# 其它类型（Slack、Linear 等）没有内置 MCP，原样通过。
BUNDLED_MCP_NAME_FOR_KIND: dict[IntegrationKind, str] = {
    IntegrationKind.JIRA: "jirac-mcp",
    IntegrationKind.GITHUB: "github-mcp",
}


class IntegrationCreate(BaseModel):
    workspace_id: str
    kind: IntegrationKind
    name: str
    config: dict[str, object]
    secrets_encrypted: str | None = None
    status: str = "active"


class IntegrationUpdate(BaseModel):
    name: str | None = None
    config: dict[str, object] | None = None
    secrets_encrypted: str | None = None
    status: str | None = None


class IntegrationRepo(AsyncRepository[Integration, IntegrationCreate, IntegrationUpdate]):
    model = Integration

    async def list_by_workspace(
        self, workspace_id: str, *, kind: IntegrationKind | None = None
    ) -> Sequence[Integration]:
        stmt = select(Integration).where(Integration.workspace_id == workspace_id)
        if kind is not None:
            stmt = stmt.where(Integration.kind == kind)
        stmt = stmt.order_by(Integration.created_at.desc(), Integration.id.desc())
        return (await self.session.scalars(stmt)).all()

    async def count_by_workspace_kind(self, workspace_id: str, kind: IntegrationKind) -> int:
        """``workspace_id`` 中已有 ``kind`` 类型集成的数量。

        供 M1d-19 服务判断 Jira / GitHub 的「首次连接」
        情形 —— 若在插入新行之前这里返回 0，则插入后的
        钩子会把该内置 MCP 服务商的 ``enabled`` 翻为 true。

        """
        from sqlalchemy import func

        stmt = (
            select(func.count())
            .select_from(Integration)
            .where(
                Integration.workspace_id == workspace_id,
                Integration.kind == kind,
            )
        )
        result: int | None = await self.session.scalar(stmt)
        return result or 0

    async def hard_delete(self, integration_id: str) -> bool:
        """按 id 硬删除一行（集成没有软删除列）。

        按 plan-05b M1d-19，该表没有 ``deleted_at``，所以断开是
        永久的。当且仅当删掉了一行时返回 ``True``。我们
        有意经 :meth:`get_by_id` 往返一次，好让 SQLAlchemy 的
        ``after_flush`` 审计监听器观察到 ``session.deleted`` 对象
        并写入 ``integration.deleted`` 审计行。

        """
        row = await self.get_by_id(integration_id)
        if row is None:
            return False
        await self.session.delete(row)
        await self.session.flush()
        return True

    async def set_status(self, integration_id: str, status: str) -> None:
        """只更新 ``status``（供 /sync 在适配器失败时翻成 ``error``）。"""
        await self.session.execute(
            update(Integration).where(Integration.id == integration_id).values(status=status)
        )

    async def enable_bundled_mcp_for_kind(self, kind: IntegrationKind) -> str | None:
        """为 ``kind`` 把内置 MCP 行的 ``enabled=true`` 翻转。

        返回被翻转的 MCP 服务商名（若 ``kind`` 没有内置映射则
        为 ``None`` —— Slack、Linear 等）。幂等：
        已 ``enabled=true`` 的行是空操作。

        内置行的 ``workspace_id IS NULL``（见
        ``packages/db/alembic/versions/20260530_0023_m1d_08_seed_bundled_jirac_and_github_mcp.py``）
        所以查找按名称 + ``workspace_id IS NULL`` 进行。

        """
        bundled_name = BUNDLED_MCP_NAME_FOR_KIND.get(kind)
        if bundled_name is None:
            return None
        await self.session.execute(
            update(McpProvider)
            .where(
                McpProvider.workspace_id.is_(None),
                McpProvider.name == bundled_name,
            )
            .values(enabled=True)
        )
        return bundled_name
