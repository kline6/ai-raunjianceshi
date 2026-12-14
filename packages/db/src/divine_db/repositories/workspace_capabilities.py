"""WorkspaceCapability 仓储 —— 每个工作区单行物化。"""

from __future__ import annotations

from pydantic import BaseModel
from sqlalchemy import select
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_db.repositories.base import AsyncRepository
from divine_shared.domain.enums import AutonomyLevel


class WorkspaceCapabilityCreate(BaseModel):
    workspace_id: str
    autonomy_level: AutonomyLevel = AutonomyLevel.MANUAL
    features_json: dict[str, object] | None = None


class WorkspaceCapabilityUpdate(BaseModel):
    autonomy_level: AutonomyLevel | None = None
    features_json: dict[str, object] | None = None


class WorkspaceCapabilityRepo(
    AsyncRepository[WorkspaceCapability, WorkspaceCapabilityCreate, WorkspaceCapabilityUpdate]
):
    model = WorkspaceCapability

    async def get(self, workspace_id: str) -> WorkspaceCapability | None:
        stmt = select(WorkspaceCapability).where(WorkspaceCapability.workspace_id == workspace_id)
        result: WorkspaceCapability | None = await self.session.scalar(stmt)
        return result

    async def upsert(
        self,
        workspace_id: str,
        autonomy: AutonomyLevel,
        features: dict[str, object],
    ) -> WorkspaceCapability:
        """为某工作区插入能力行，或就地更新它。

        ``workspace_id`` 带唯一约束，所以至多一行；
        第二次调用会变更已有行，而不是插入重复行。

        """
        row = await self.get(workspace_id)
        if row is None:
            row = WorkspaceCapability(
                workspace_id=workspace_id,
                autonomy_level=autonomy,
                features_json=features,
            )
            self.session.add(row)
        else:
            row.autonomy_level = autonomy
            row.features_json = features
        await self.session.flush()
        return row
