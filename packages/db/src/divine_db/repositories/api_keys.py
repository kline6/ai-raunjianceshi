"""程序化 API 密钥的仓储。

仅负责查询面 —— 令牌生成、哈希与审计属于 API
服务层。密钥按其 SHA-256 哈希查找（绝不按明文）。

"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from divine_db.ids import new_id
from divine_db.models.api_key import ApiKey

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence

    from sqlalchemy import Select
    from sqlalchemy.ext.asyncio import AsyncSession


class ApiKeyRepo:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        workspace_id: str,
        name: str,
        key_prefix: str,
        key_hash: str,
        key_encrypted: str,
        created_by: uuid.UUID | None,
        expires_at: datetime | None,
    ) -> ApiKey:
        row = ApiKey(
            id=new_id(),
            workspace_id=workspace_id,
            name=name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            key_encrypted=key_encrypted,
            created_by=created_by,
            expires_at=expires_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    @staticmethod
    def _owned_by(
        stmt: Select[tuple[ApiKey]], created_by: uuid.UUID | None
    ) -> Select[tuple[ApiKey]]:
        """追加 list/revoke 共用的可选创建者过滤条件。"""
        return stmt if created_by is None else stmt.where(ApiKey.created_by == created_by)

    async def list_active(
        self, workspace_id: str, created_by: uuid.UUID | None = None
    ) -> Sequence[ApiKey]:
        """某工作区的未撤销密钥，最新的在前。

        ``created_by`` 把结果收窄到某个创建者的密钥 —— 这就是 QA
        的作用域规则：成员可列出自己签发的，管理员看到全部。

        """
        stmt = self._owned_by(
            select(ApiKey).where(ApiKey.workspace_id == workspace_id, ApiKey.revoked_at.is_(None)),
            created_by,
        )
        result = await self.session.scalars(stmt.order_by(ApiKey.created_at.desc()))
        return result.all()

    async def get_by_id(self, workspace_id: str, key_id: str) -> ApiKey | None:
        row: ApiKey | None = await self.session.scalar(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == workspace_id)
        )
        return row

    async def get_active_by_hash(self, key_hash: str) -> ApiKey | None:
        """按哈希查找可用于认证的有效密钥（跨工作区）。

        密钥未知、已撤销或已过期时返回 ``None`` —— 三种情况
        调用方同等对待（401），绝不泄漏是哪一种。

        """
        row = await self.session.scalar(
            select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
        )
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at <= datetime.now(UTC):
            return None
        return row

    async def revoke(
        self, workspace_id: str, key_id: str, created_by: uuid.UUID | None = None
    ) -> ApiKey | None:
        """撤销密钥；``created_by`` 把撤销限定为属主自己的密钥。

        密钥不存在、已撤销，或（当设置了 ``created_by`` 时）
        属于他人时返回 ``None`` —— 调用方一律以 404
        呈现，不做区分。

        """
        stmt = self._owned_by(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == workspace_id),
            created_by,
        )
        row = await self.session.scalar(stmt)
        if row is None or row.revoked_at is not None:
            return None
        row.revoked_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def touch_last_used(self, key: ApiKey) -> None:
        key.last_used_at = datetime.now(UTC)
        await self.session.flush()
