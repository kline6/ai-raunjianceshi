"""Document exports scoped by project -> workspace. UAT 验收报告 PDF。"""

from __future__ import annotations

from divine_db.audit import write_audit
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from divine_api.auth.db import get_async_session
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.services.uat_document import Locale
from divine_api.services.uat_document_service import UatDocumentService, UatExportError

router = APIRouter(prefix="/api/v1", tags=["exports"])


class UatExportBody(BaseModel):
    case_ids: list[str] = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=200)
    locale: Locale = "zh"


@router.post("/projects/{project_id}/exports/uat", response_class=Response)
async def export_uat_document(
    project_id: str,
    body: UatExportBody,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """根据选中的测试用例生成带 Divine 品牌的 UAT 签署 PDF。

    每个用例贡献其最近一次执行的状态 + 截图证据。这是
    确定性过程。无需 LLM。任选用例不属于本工作区时返回 404。
    """
    service = UatDocumentService(session)
    try:
        pdf = await service.build_pdf(
            project_id=project_id,
            workspace_id=ctx.workspace_id,
            case_ids=body.case_ids,
            title=body.title,
            locale=body.locale,
        )
    except UatExportError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="uat_export",
        resource_type="project",
        resource_id=project_id,
        metadata={"case_count": len(body.case_ids), "locale": body.locale},
    )
    await session.commit()
    filename = f"uat-{project_id}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
