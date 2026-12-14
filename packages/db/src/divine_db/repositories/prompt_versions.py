"""PromptVersion 仓储（M3-5）。

支撑提示词漂移防护：:meth:`get_hash` 返回已存的内容哈希，
于是 agent 的 ``prompts.loader`` 能拒绝就地编辑，而 :meth:`ensure`
把 ``(name, version)`` 恰好注册一次（它绝不覆盖已有行的内容 ——
提升版本号才是修改提示词的契约）。

"""

from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.prompt_version import PromptVersion
from divine_db.repositories.base import AsyncRepository


class PromptVersionCreate(BaseModel):
    name: str
    version: str
    content: str
    hash: str


class PromptVersionUpdate(BaseModel):
    content: str | None = None
    hash: str | None = None


class PromptVersionRepo(AsyncRepository[PromptVersion, PromptVersionCreate, PromptVersionUpdate]):
    model = PromptVersion

    async def get(self, name: str, version: str) -> PromptVersion | None:
        stmt = select(PromptVersion).where(
            PromptVersion.name == name, PromptVersion.version == version
        )
        row: PromptVersion | None = await self.session.scalar(stmt)
        return row

    async def get_hash(self, name: str, version: str) -> str | None:
        row = await self.get(name, version)
        return row.hash if row is not None else None

    async def ensure(
        self, name: str, version: str, content: str, content_hash: str
    ) -> PromptVersion:
        """返回已存在的 ``(name, version)`` 行，不存在则插入。

        不修改已有行 —— 磁盘与 DB 之间的漂移由加载器
        呈现，而不是在这里静默修复。

        """
        existing = await self.get(name, version)
        if existing is not None:
            return existing
        row = PromptVersion(name=name, version=version, content=content, hash=content_hash)
        self.session.add(row)
        await self.session.flush()
        return row
