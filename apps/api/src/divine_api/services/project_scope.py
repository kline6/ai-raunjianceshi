"""API 服务共用的「项目归属某工作区」校验。"""

from __future__ import annotations

from divine_db.repositories.projects import ProjectRepo


async def project_belongs_to_workspace(
    repo: ProjectRepo, project_id: str, workspace_id: str
) -> bool:
    project = await repo.get_by_id(project_id)
    return project is not None and project.workspace_id == workspace_id
