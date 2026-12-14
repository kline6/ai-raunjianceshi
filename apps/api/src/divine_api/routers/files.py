"""工作区文件存储——通过 API 上传 / 签名 / 删除产物二进制。

生命周期发布器与 MCP 客户端把产物字节推到这里，而不是
直接对接 S3，从而使对象存储凭证留在服务端（不出现在
``.mcp.json`` / CI 环境变量里）。每个对象都按调用方的工作区
划分命名空间，读 / 删路径拒绝该前缀之外的 key——一个密钥只能触碰
自己上传的对象。认证方式为 API 密钥**或**会话（与 ingest 路径相同）。
"""

import base64
import mimetypes
import os
from pathlib import Path

import anyio
from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_shared.domain.enums import Role

from divine_api.auth.db import get_async_session
from divine_api.deps.api_key import tenant_via_api_key_or_session
from divine_api.deps.scope import TenantContext
from divine_api.schemas.files import (
    FileSignedUrl,
    FileUploadResult,
    FixtureUploadRequest,
    FixtureUploadResponse,
)
from divine_api.services import file_storage

router = APIRouter(prefix="/api/v1", tags=["files"])

# 上限 512 MiB——足以容纳执行录像 + trace，又不至于让
# 客户端在单个请求里耗尽内存 / 存储。
_MAX_UPLOAD_BYTES = 512 * 1024 * 1024

_FILE_WRITER_ROLES: frozenset[Role] = frozenset({Role.QA, Role.ADMIN, Role.OWNER})


def _require_file_writer(
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
) -> TenantContext:
    if ctx.role not in _FILE_WRITER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permission denied: QA role or higher is required to upload or delete workspace files.",
        )
    return ctx


@router.post("/files", response_model=FileUploadResult, status_code=status.HTTP_201_CREATED)
async def upload_file(
    file: UploadFile = File(description="产物二进制（录屏、截图、trace 等）。"),
    ctx: TenantContext = Depends(_require_file_writer),
    session: AsyncSession = Depends(get_async_session),
) -> FileUploadResult:
    """把上传的二进制存入工作区对象存储，返回其 s3:// URL。"""
    size = file.size
    if size is None:
        # 针对省略 multipart 大小元数据的 ASGI 客户端做防御性兜底。
        def _measure() -> int:
            file.file.seek(0, 2)
            return file.file.tell()

        size = await anyio.to_thread.run_sync(_measure)
        await file.seek(0)
    if size == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="empty file")
    if size > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"file exceeds {_MAX_UPLOAD_BYTES} bytes",
        )
    content_type = file.content_type or "application/octet-stream"
    await file.seek(0)
    url, key, stored_size = await file_storage.upload_fileobj(
        workspace_id=ctx.workspace_id,
        filename=file.filename or "file",
        source=file.file,
        size=size,
        content_type=content_type,
    )
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="file.upload",
        resource_type="file",
        # ``resource_id`` 是 varchar(64)；完整 S3 key 可能超长，因此
        # 按对象 key 里那段短 uuid 记审计，并把完整 key 放进 metadata。
        resource_id=file_storage.object_id(key),
        metadata={"key": key, "size_bytes": stored_size, "mime_type": content_type},
    )
    await session.commit()
    return FileUploadResult(url=url, key=key, size_bytes=stored_size, mime_type=content_type)


@router.get("/files/signed-url", response_model=FileSignedUrl)
async def sign_file(
    key: str = Query(description="上传返回的工作区作用域对象键。"),
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
) -> FileSignedUrl:
    """为调用方拥有的对象返回预签名 GET URL（否则 404）。"""
    if not file_storage.key_in_workspace(key, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    url = await file_storage.presign_get(key)
    return FileSignedUrl(url=url, expires_in_seconds=file_storage.SIGNED_URL_TTL_SECONDS)


@router.get("/files/raw")
async def get_file_raw(
    key: str = Query(description="上传返回的工作区作用域对象键。"),
    ctx: TenantContext = Depends(tenant_via_api_key_or_session),
) -> FileResponse:
    """从磁盘流式返回调用方拥有的单个对象（本地模式——即签名 URL 的目标）。"""
    if not file_storage.key_in_workspace(key, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    try:
        path = file_storage.local_path(key)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="file not found"
        ) from None
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=mime)


@router.delete("/files", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    key: str = Query(description="要删除的工作区作用域对象键。"),
    ctx: TenantContext = Depends(_require_file_writer),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    """删除调用方拥有的对象（重复删除安全；越界 key 返回 404）。"""
    if not file_storage.key_in_workspace(key, ctx.workspace_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="file not found")
    try:
        await file_storage.delete(key)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="file not found"
        ) from None
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="file.delete",
        resource_type="file",
        resource_id=file_storage.object_id(key),
        metadata={"key": key},
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/fixtures/upload",
    response_model=FixtureUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_fixtures(
    payload: FixtureUploadRequest,
    ctx: TenantContext = Depends(_require_file_writer),
    session: AsyncSession = Depends(get_async_session),
) -> FixtureUploadResponse:
    """把一个或多个 base64 编码的夹具存入工作区存储，供测试步骤使用。"""
    if not payload.files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="no files provided")

    fixture_dir = Path("fixtures") / ctx.workspace_id
    fixture_dir.mkdir(parents=True, exist_ok=True)

    saved_paths: list[str] = []
    saved_names: list[str] = []

    for item in payload.files:
        raw_name = item.file_name or "sample.txt"
        safe_name = os.path.basename(raw_name).replace("..", "") or "sample.txt"
        b64 = item.base64
        if "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"invalid base64 for file {safe_name}: {exc}",
            ) from exc

        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"file {safe_name} exceeds maximum upload size",
            )

        target_path = fixture_dir / safe_name
        target_path.write_bytes(raw_bytes)

        rel_path = f"fixtures/{ctx.workspace_id}/{safe_name}"
        saved_paths.append(rel_path)
        saved_names.append(safe_name)

    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="fixture.upload",
        resource_type="fixture",
        resource_id=saved_names[0],
        metadata={"count": len(saved_names), "files": saved_names},
    )
    await session.commit()
    return FixtureUploadResponse(fixture_paths=saved_paths, file_names=saved_names)
