"""MCP 服务商注册表 CRUD——集成 → MCP 服务器（docs/MCP_PLUGINS.md §5）。

按工作区限定的 MCP 服务器注册表。列表 / 详情读取路径在工作区注册的自定义
行之上，额外呈现内置服务商（``api-http-mcp`` / ``playwright-mcp`` / ``postgres-mcp``
以及 M2-10 的新增项）。密钥**绝不**解密到响应上——模型里的
``secrets_json_encrypted`` 列留在服务端；读取只暴露名称 + 传输方式 + 健康状态 +
已发现的工具目录。

里程碑历史：
* M1b 交付只读的 ``GET /mcp/providers``。
* M2-6 增加完整 CRUD 接口面（``POST`` / ``GET :id`` / ``PATCH`` / ``DELETE``）。
* M2-7 在注册时叠加连接 → 握手 → ``tools/list`` 校验。
* M2-8 增加 ``/discover`` + ``/invoke``（工具浏览器）。

内置服务商是只读的：它们携带合成的 ``builtin:<name>`` id，
不可编辑或删除（工作区通过注册同 ``name`` 的自定义行来覆盖——见
:mod:`divine_mcp.registry`）。
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.audit import write_audit
from divine_db.repositories.mcp_providers import (
    McpProviderCreate,
    McpProviderRepo,
    McpProviderUpdate,
)
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_mcp.discovery import (
    DiscoveryResult,
    McpDiscoveryError,
    discover_provider,
    invoke_tool,
)
from divine_mcp.errors import McpToolFailed, McpToolTimeout
from divine_mcp.models import McpProviderConfig as ProbeConfig
from divine_mcp.models import McpTransport as ProbeTransport
from divine_mcp.proc import split_command
from divine_mcp.providers.builtin_specs import BUILTIN_SPECS
from divine_mcp.routing import DEFAULT_ROUTING
from divine_shared.domain.enums import AutonomyLevel, McpTransport, Role, TargetKind

from divine_api.auth.db import get_async_session
from divine_api.deps.role import require_role
from divine_api.deps.scope import TenantContext, require_workspace_membership
from divine_api.deps.tier import ensure_llm_ready

router = APIRouter(prefix="/api/v1", tags=["mcp"])

_WRITE_ROLES = {Role.QA, Role.ADMIN, Role.OWNER}
_ADMIN_ROLES = {Role.ADMIN, Role.OWNER}
_BUILTIN_PREFIX = "builtin:"
_NOT_FOUND = "provider not found"
_BUILTIN_READONLY = "bundled providers are read-only"


# ---------------------------------------------------------------------------
# 数据结构定义
# ---------------------------------------------------------------------------


class McpProviderTool(BaseModel):
    """单个工具条目（名称 + 描述 + 展平后的参数结构预览）。"""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    description: str = ""
    arg_schema: dict[str, Any] | None = Field(default=None, alias="argSchema")


class McpProviderPublic(BaseModel):
    """摘要行——名称 + 传输方式 + 健康状态 + 工具名（不含密钥）。"""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    kind: str
    transport: str
    endpoint: str
    health_status: str = Field(default="unknown", alias="healthStatus")
    last_health_at: datetime | None = Field(default=None, alias="lastHealthAt")
    is_bundled: bool = Field(default=False, alias="isBundled")
    enabled: bool = True
    is_default_for_target: dict[str, bool] = Field(default_factory=dict, alias="isDefaultForTarget")
    tools: list[McpProviderTool] = Field(default_factory=list)


class McpProviderDetail(McpProviderPublic):
    """详情行——摘要 + 配置预览（密钥已脱敏）+ 版本钉。"""

    model_config = ConfigDict(populate_by_name=True)

    config_json: dict[str, Any] = Field(default_factory=dict, alias="configJson")
    has_secrets: bool = Field(default=False, alias="hasSecrets")
    command_pin: str | None = Field(default=None, alias="commandPin")
    image_pin: str | None = Field(default=None, alias="imagePin")
    version_pin: str | None = Field(default=None, alias="versionPin")
    git_ref: str | None = Field(default=None, alias="gitRef")


class McpProvidersResponse(BaseModel):
    """``GET /mcp/providers`` 的响应外壳（内置服务商 + 自定义行）。"""

    items: list[McpProviderPublic] = Field(default_factory=list)


class McpProviderCreateBody(BaseModel):
    """``POST /mcp/providers`` 的请求体——注册一个自定义 MCP 服务器。"""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(min_length=1, max_length=64)
    endpoint: str = Field(min_length=1, max_length=1024)
    transport: McpTransport
    config_json: dict[str, Any] | None = Field(default=None, alias="configJson")
    secrets_json: dict[str, Any] | str | None = Field(default=None, alias="secretsJson")
    is_default_for_target: dict[str, bool] | None = Field(default=None, alias="isDefaultForTarget")
    # 为 True（默认）时，服务器会先连接、握手并运行 tools/list，
    # 然后才持久化（M2-7）。设为 False 可跳过实况探测直接注册
    # （例如灌数据，或服务商暂时还不可达）。
    validate_on_register: bool = Field(default=True, alias="validate")


class McpProviderProbeResult(BaseModel):
    """``POST /mcp/providers/test-connection`` 的响应——试运行发现。"""

    model_config = ConfigDict(populate_by_name=True)

    ok: bool
    tools: list[McpProviderTool] = Field(default_factory=list)
    server_version: str | None = Field(default=None, alias="serverVersion")


class RoutingRule(BaseModel):
    """一条生效的 ``target_kind`` -> 服务商路由记录。"""

    model_config = ConfigDict(populate_by_name=True)

    target_kind: str = Field(alias="targetKind")
    primary: str
    fallback: str | None = None
    is_override: bool = Field(default=False, alias="isOverride")


class McpRoutingResponse(BaseModel):
    """``GET /mcp/routing``——默认表叠加工作区覆盖。"""

    items: list[RoutingRule] = Field(default_factory=list)


class RoutingRuleInput(BaseModel):
    """``PUT /mcp/routing`` 中的一条覆盖规则。"""

    primary: str = Field(min_length=1)
    fallback: str | None = None


class McpRoutingUpdateBody(BaseModel):
    """``PUT /mcp/routing`` 的请求体——替换工作区覆盖映射。"""

    overrides: dict[str, RoutingRuleInput] = Field(default_factory=dict)


class McpInvokeBody(BaseModel):
    """``POST /mcp/providers/:id/invoke`` 的请求体——开发辅助用的临时工具调用。"""

    tool: str = Field(min_length=1)
    arguments: dict[str, Any] = Field(default_factory=dict)


class McpInvokeResult(BaseModel):
    """临时工具调用的规范化结果（工具浏览器）。"""

    model_config = ConfigDict(populate_by_name=True)

    ok: bool
    output: dict[str, Any] = Field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = Field(default=0, alias="durationMs")
    error: str | None = None


class McpProviderUpdateBody(BaseModel):
    """``PATCH /mcp/providers/:id`` 的请求体——对自定义行做局部更新。"""

    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, max_length=120)
    kind: str | None = Field(default=None, max_length=64)
    endpoint: str | None = Field(default=None, max_length=1024)
    transport: McpTransport | None = None
    config_json: dict[str, Any] | None = Field(default=None, alias="configJson")
    secrets_json: dict[str, Any] | str | None = Field(default=None, alias="secretsJson")
    is_default_for_target: dict[str, bool] | None = Field(default=None, alias="isDefaultForTarget")
    enabled: bool | None = None


# ---------------------------------------------------------------------------
# 规范化函数
# ---------------------------------------------------------------------------


def _normalize_tools(config_json: dict[str, Any]) -> list[McpProviderTool]:
    """把 ``config_json['tools']`` 统一整理成工具列表。

    内置服务商存的是纯 ``list[str]`` 工具名；自定义服务商存的是从
    ``tools/list`` 发现的 ``list[{name, description, input_schema}]``。
    """
    raw = config_json.get("tools", [])
    if not isinstance(raw, list):
        return []
    out: list[McpProviderTool] = []
    for entry in raw:
        if isinstance(entry, str):
            out.append(McpProviderTool(name=entry))
        elif isinstance(entry, dict) and entry.get("name"):
            schema = entry.get("input_schema") or entry.get("argSchema") or {}
            props = schema.get("properties", {}) if isinstance(schema, dict) else {}
            out.append(
                McpProviderTool(
                    name=str(entry["name"]),
                    description=str(entry.get("description", "")),
                    arg_schema=props or None,
                )
            )
    return out


def _builtin_summaries() -> list[McpProviderPublic]:
    """把每个内置服务商呈现为只读的摘要行。"""
    return [
        McpProviderPublic(
            id=spec.id,
            name=spec.name,
            kind=spec.kind,
            transport=spec.transport.value,
            endpoint=spec.endpoint,
            health_status="unknown",
            is_bundled=True,
            enabled=True,
            is_default_for_target=dict(spec.is_default_for_target),
            tools=_normalize_tools(spec.config_json),
        )
        for spec in BUILTIN_SPECS
    ]


def _builtin_detail(spec_id: str) -> McpProviderDetail | None:
    for spec in BUILTIN_SPECS:
        if spec.id == spec_id:
            return McpProviderDetail(
                id=spec.id,
                name=spec.name,
                kind=spec.kind,
                transport=spec.transport.value,
                endpoint=spec.endpoint,
                health_status="unknown",
                is_bundled=True,
                enabled=True,
                is_default_for_target=dict(spec.is_default_for_target),
                tools=_normalize_tools(spec.config_json),
                config_json=dict(spec.config_json),
                has_secrets=False,
            )
    return None


def _row_to_summary(row: Any) -> McpProviderPublic:
    transport = row.transport.value if hasattr(row.transport, "value") else str(row.transport)
    return McpProviderPublic(
        id=row.id,
        name=row.name,
        kind=row.kind,
        transport=transport,
        endpoint=row.endpoint,
        health_status=row.health_status,
        last_health_at=row.last_health_at,
        is_bundled=False,
        enabled=row.enabled,
        is_default_for_target=dict(row.is_default_for_target or {}),
        tools=_normalize_tools(row.config_json or {}),
    )


def _row_to_detail(row: Any) -> McpProviderDetail:
    transport = row.transport.value if hasattr(row.transport, "value") else str(row.transport)
    # 配置预览绝不含密钥（密钥存放在 secrets_json_encrypted 中）。
    return McpProviderDetail(
        id=row.id,
        name=row.name,
        kind=row.kind,
        transport=transport,
        endpoint=row.endpoint,
        health_status=row.health_status,
        last_health_at=row.last_health_at,
        is_bundled=False,
        enabled=row.enabled,
        is_default_for_target=dict(row.is_default_for_target or {}),
        tools=_normalize_tools(row.config_json or {}),
        config_json=dict(row.config_json or {}),
        has_secrets=row.secrets_json_encrypted is not None,
        command_pin=row.command_pin,
        image_pin=row.image_pin,
        version_pin=row.version_pin,
        git_ref=row.git_ref,
    )


def _serialize_secrets(secrets: dict[str, Any] | str | None) -> str | None:
    if secrets is None:
        return None
    if isinstance(secrets, str):
        return secrets
    return json.dumps(secrets)


def _build_config_json(
    transport: McpTransport, endpoint: str, config_json: dict[str, Any] | None
) -> dict[str, Any]:
    """把调用方配置与推导出的开关合并。

    对 stdio 服务商，``endpoint`` 是一条 shell 命令；当调用方未提供
    ``config_json['command']`` 时，我们把它解析进 ``config_json['command']``
    （argv 列表），使注册表 / 客户端无需重新解析即可拉起它。
    """
    cfg: dict[str, Any] = dict(config_json or {})
    if transport == McpTransport.STDIO and "command" not in cfg and endpoint:
        cfg["command"] = split_command(endpoint)
    return cfg


def _secrets_env(secrets: dict[str, Any] | str | None) -> dict[str, str]:
    """把只写的密钥载荷整理成探测用的字符串环境变量。

    按 MCP_PLUGINS §6，密钥以环境变量形式注入（子）进程 / 握手
    上下文——绝不写日志。若传入的是 JSON 字符串，会先解析。
    """
    if secrets is None:
        return {}
    parsed: dict[str, Any]
    if isinstance(secrets, str):
        try:
            loaded = json.loads(secrets)
        except json.JSONDecodeError:
            return {}
        parsed = loaded if isinstance(loaded, dict) else {}
    else:
        parsed = secrets
    return {str(k): str(v) for k, v in parsed.items()}


def _probe_config(
    *,
    workspace_id: str,
    name: str,
    kind: str,
    endpoint: str,
    transport: McpTransport,
    config_json: dict[str, Any] | None,
    secrets_json: dict[str, Any] | str | None,
) -> ProbeConfig:
    """为发现探测构建内存中的服务商配置（不落数据库行）。"""
    cfg = _build_config_json(transport, endpoint, config_json)
    env = {str(k): str(v) for k, v in (cfg.get("env") or {}).items()}
    env.update(_secrets_env(secrets_json))
    return ProbeConfig(
        id="probe",
        workspace_id=workspace_id,
        name=name,
        kind=kind,
        transport=ProbeTransport(transport.value),
        endpoint=endpoint,
        command=list(cfg.get("command", [])),
        env=env,
        config_json=cfg,
        spawn_timeout_seconds=float(cfg.get("spawn_timeout_seconds", 15.0)),
    )


def _row_probe_config(row: Any) -> ProbeConfig:
    """从持久化的行构建探测配置（把密钥解密进环境变量）。

    ``row.secrets_json_encrypted`` 读回来就是已解密的明文 JSON
    字符串（``EncryptedBytes`` 透明往返）——直接喂给
    :func:`_secrets_env`。
    """
    transport_value = row.transport.value if hasattr(row.transport, "value") else str(row.transport)
    return _probe_config(
        workspace_id=row.workspace_id,
        name=row.name,
        kind=row.kind,
        endpoint=row.endpoint,
        transport=McpTransport(transport_value),
        config_json=dict(row.config_json or {}),
        secrets_json=row.secrets_json_encrypted,
    )


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/mcp/providers", response_model=McpProvidersResponse)
async def list_mcp_providers(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> McpProvidersResponse:
    """列出 MCP 服务商——内置服务商（已钉版本）+ 自定义的工作区行。"""
    rows = await McpProviderRepo(session).list_by_workspace(workspace_id=ctx.workspace_id)
    return McpProvidersResponse(items=[*_builtin_summaries(), *(_row_to_summary(r) for r in rows)])


@router.get("/mcp/providers/{provider_id}", response_model=McpProviderDetail)
async def get_mcp_provider(
    provider_id: str,
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> McpProviderDetail:
    """服务商详情——配置预览 + 已发现的工具目录（不含密钥）。"""
    if provider_id.startswith(_BUILTIN_PREFIX):
        builtin = _builtin_detail(provider_id)
        if builtin is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        return builtin
    repo = McpProviderRepo(session)
    row = await repo.get_by_id(provider_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return _row_to_detail(row)


@router.post(
    "/mcp/providers",
    response_model=McpProviderDetail,
    status_code=status.HTTP_201_CREATED,
)
async def create_mcp_provider(
    body: McpProviderCreateBody,
    ctx: TenantContext = Depends(require_role(_WRITE_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpProviderDetail:
    """注册一个自定义 MCP 服务器。

    当 ``validate=true``（默认）时，服务器会连接、执行 MCP
    ``initialize`` 握手、运行 ``tools/list``，并持久化发现的
    目录 + ``health_status=ok`` + 版本钉（M2-7）。探测失败会以
    ``422 MCP_REGISTRATION_FAILED`` 拒绝注册，且不写入任何行。
    """
    repo = McpProviderRepo(session)
    if await repo.get_by_name(ctx.workspace_id, body.name) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"provider {body.name!r} already exists in this workspace",
        )

    config_json = _build_config_json(body.transport, body.endpoint, body.config_json)
    discovery: DiscoveryResult | None = None
    if body.validate_on_register:
        try:
            discovery = await discover_provider(
                _probe_config(
                    workspace_id=ctx.workspace_id,
                    name=body.name,
                    kind=body.kind,
                    endpoint=body.endpoint,
                    transport=body.transport,
                    config_json=body.config_json,
                    secrets_json=body.secrets_json,
                )
            )
        except McpDiscoveryError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "MCP_REGISTRATION_FAILED", "message": str(exc)},
            ) from exc
        config_json["tools"] = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in discovery.tools
        ]

    row = await repo.create(
        McpProviderCreate(
            workspace_id=ctx.workspace_id,
            name=body.name,
            kind=body.kind,
            endpoint=body.endpoint,
            transport=body.transport,
            config_json=config_json,
            secrets_json_encrypted=_serialize_secrets(body.secrets_json),
            is_default_for_target=body.is_default_for_target or {},
        )
    )
    if discovery is not None:
        row.health_status = "ok"
        if body.transport == McpTransport.STDIO:
            row.command_pin = body.endpoint[:200]
        elif discovery.server_version is not None:
            row.version_pin = discovery.server_version[:100]
        await session.flush()
    await session.commit()
    await session.refresh(row)
    return _row_to_detail(row)


@router.post("/mcp/providers/test-connection", response_model=McpProviderProbeResult)
async def test_mcp_connection(
    body: McpProviderCreateBody,
    ctx: TenantContext = Depends(require_role(_WRITE_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpProviderProbeResult:
    """试运行连接 + ``tools/list``，但不持久化（M2-7 的注册弹窗）。

    让 UI 在用户保存之前就能更新表单上的状态小标。失败
    以 ``422 MCP_REGISTRATION_FAILED`` 报出。
    """
    try:
        discovery = await discover_provider(
            _probe_config(
                workspace_id=ctx.workspace_id,
                name=body.name,
                kind=body.kind,
                endpoint=body.endpoint,
                transport=body.transport,
                config_json=body.config_json,
                secrets_json=body.secrets_json,
            )
        )
    except McpDiscoveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "MCP_REGISTRATION_FAILED", "message": str(exc)},
        ) from exc
    return McpProviderProbeResult(
        ok=True,
        tools=[
            McpProviderTool(
                name=t.name,
                description=t.description,
                arg_schema=t.input_schema.get("properties") or None,
            )
            for t in discovery.tools
        ],
        server_version=discovery.server_version,
    )


@router.patch("/mcp/providers/{provider_id}", response_model=McpProviderDetail)
async def update_mcp_provider(
    provider_id: str,
    body: McpProviderUpdateBody,
    ctx: TenantContext = Depends(require_role(_WRITE_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpProviderDetail:
    """修补一个自定义服务商。内置服务商只读（409）。"""
    if provider_id.startswith(_BUILTIN_PREFIX):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_BUILTIN_READONLY)
    repo = McpProviderRepo(session)
    row = await repo.get_by_id(provider_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)

    transport = body.transport or row.transport
    config_json = body.config_json
    if config_json is not None or body.endpoint is not None:
        endpoint = body.endpoint if body.endpoint is not None else row.endpoint
        config_json = _build_config_json(transport, endpoint, config_json or dict(row.config_json))

    update = McpProviderUpdate(
        name=body.name,
        kind=body.kind,
        endpoint=body.endpoint,
        transport=body.transport,
        config_json=config_json,
        secrets_json_encrypted=_serialize_secrets(body.secrets_json),
        is_default_for_target=body.is_default_for_target,
    )
    updated = await repo.update(provider_id, update)
    assert updated is not None  # 行存在；上面已守卫
    # ``enabled`` 不在更新 DTO 上——提供时直接设置。
    if body.enabled is not None:
        updated.enabled = body.enabled
        await session.flush()
    await session.commit()
    await session.refresh(updated)
    return _row_to_detail(updated)


@router.delete("/mcp/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mcp_provider(
    provider_id: str,
    ctx: TenantContext = Depends(require_role(_WRITE_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    """删除一个自定义服务商。内置服务商只读（409）。"""
    if provider_id.startswith(_BUILTIN_PREFIX):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_BUILTIN_READONLY)
    repo = McpProviderRepo(session)
    row = await repo.get_by_id(provider_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    await repo.delete(provider_id)
    await session.commit()


@router.post("/mcp/providers/{provider_id}/discover", response_model=McpProviderDetail)
async def discover_mcp_provider(
    provider_id: str,
    ctx: TenantContext = Depends(require_role(_WRITE_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpProviderDetail:
    """对自定义服务商重新运行 ``tools/list`` 并持久化目录（M2-8）。

    更新 ``config_json.tools`` + ``health_status`` + ``last_health_at``（当服务器
    通告时还更新 ``version_pin``）。内置服务商只读（409）。
    """
    if provider_id.startswith(_BUILTIN_PREFIX):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_BUILTIN_READONLY)
    repo = McpProviderRepo(session)
    row = await repo.get_by_id(provider_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)

    try:
        discovery = await discover_provider(_row_probe_config(row))
    except McpDiscoveryError as exc:
        row.health_status = "down"
        row.last_health_at = datetime.now(UTC)
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "MCP_REGISTRATION_FAILED", "message": str(exc)},
        ) from exc

    config_json = dict(row.config_json or {})
    config_json["tools"] = [
        {"name": t.name, "description": t.description, "input_schema": t.input_schema}
        for t in discovery.tools
    ]
    row.config_json = config_json
    row.health_status = "ok"
    row.last_health_at = datetime.now(UTC)
    if discovery.server_version is not None:
        row.version_pin = discovery.server_version[:100]
    await session.commit()
    await session.refresh(row)
    return _row_to_detail(row)


@router.post("/mcp/providers/{provider_id}/invoke", response_model=McpInvokeResult)
async def invoke_mcp_provider(
    provider_id: str,
    body: McpInvokeBody,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpInvokeResult:
    """开发辅助：对自定义服务商临时调用一个工具（工具浏览器）。

    角色门禁为 ``ADMIN``+（MCP_PLUGINS §11），并在运行时层面受 LLM
    门禁约束：不变式「LLM 未校验 => MCP 不可用」在这条直接执行路径上
    同样成立，不只是执行与代理。每次调用都记审计日志，带
    ``invocation_source=tool_browser`` 与 ``arg_hash``（原始参数不会
    持久化）。内置服务商在此不可临时调用（409）——它们经
    执行器运行。工具失败以 ``ok=false`` 加错误消息报出。
    """
    await ensure_llm_ready(session, ctx.workspace_id)
    if provider_id.startswith(_BUILTIN_PREFIX):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="bundled providers are invoked through runs, not the tool browser",
        )
    repo = McpProviderRepo(session)
    row = await repo.get_by_id(provider_id)
    if row is None or row.workspace_id != ctx.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)

    arg_hash = hashlib.sha256(
        json.dumps(body.arguments, sort_keys=True, default=str).encode()
    ).hexdigest()
    try:
        result = await invoke_tool(_row_probe_config(row), body.tool, body.arguments)
    except McpDiscoveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "MCP_REGISTRATION_FAILED", "message": str(exc)},
        ) from exc
    except (McpToolFailed, McpToolTimeout) as exc:
        await _audit_invoke(session, ctx, row, body.tool, arg_hash, "failed")
        return McpInvokeResult(ok=False, error=str(exc))

    await _audit_invoke(session, ctx, row, body.tool, arg_hash, "ok")
    return McpInvokeResult(
        ok=result.ok,
        output=result.output,
        stdout=result.stdout,
        stderr=result.stderr,
        duration_ms=result.duration_ms,
    )


async def _audit_invoke(
    session: AsyncSession,
    ctx: TenantContext,
    row: Any,
    tool: str,
    arg_hash: str,
    outcome: str,
) -> None:
    """追加工具浏览器的调用审计行（原始参数绝不存储）。"""
    await write_audit(
        session,
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        action="mcp.invoke",
        resource_type="mcp_provider",
        resource_id=row.name,
        metadata={
            "tool": tool,
            "arg_hash": arg_hash,
            "outcome": outcome,
            "invocation_source": "tool_browser",
        },
    )
    await session.commit()


# ---------------------------------------------------------------------------
# 路由覆盖（M2-9）——按工作区把 target_kind -> 服务商
# ---------------------------------------------------------------------------


def _routing_items(overrides: dict[str, Any]) -> list[RoutingRule]:
    """构建生效的路由表：内置默认值叠加工作区覆盖。"""
    items: list[RoutingRule] = []
    for tk in TargetKind:
        default_primary, default_fallback = DEFAULT_ROUTING.get(tk, ("", None))
        rule = overrides.get(tk.value) if isinstance(overrides, dict) else None
        if isinstance(rule, dict) and rule.get("primary"):
            items.append(
                RoutingRule(
                    target_kind=tk.value,
                    primary=str(rule["primary"]),
                    fallback=rule.get("fallback"),
                    is_override=True,
                )
            )
        else:
            items.append(
                RoutingRule(
                    target_kind=tk.value,
                    primary=default_primary,
                    fallback=default_fallback,
                    is_override=False,
                )
            )
    return items


async def _known_provider_names(session: AsyncSession, workspace_id: str) -> set[str]:
    """本工作区中可路由的名称：内置服务商 + 已启用的自定义行。"""
    rows = await McpProviderRepo(session).list_by_workspace(workspace_id)
    names = {spec.name for spec in BUILTIN_SPECS}
    names |= {r.name for r in rows if r.enabled}
    return names


@router.get("/mcp/routing", response_model=McpRoutingResponse)
async def get_mcp_routing(
    ctx: TenantContext = Depends(require_workspace_membership),
    session: AsyncSession = Depends(get_async_session),
) -> McpRoutingResponse:
    """生效的路由表——内置默认值叠加工作区覆盖。"""
    cap = await WorkspaceCapabilityRepo(session).get(ctx.workspace_id)
    raw = cap.features_json.get("routing_overrides") if cap else None
    overrides = raw if isinstance(raw, dict) else {}
    return McpRoutingResponse(items=_routing_items(overrides))


@router.put("/mcp/routing", response_model=McpRoutingResponse)
async def put_mcp_routing(
    body: McpRoutingUpdateBody,
    ctx: TenantContext = Depends(require_role(_ADMIN_ROLES)),
    session: AsyncSession = Depends(get_async_session),
) -> McpRoutingResponse:
    """替换工作区的路由覆盖（由执行器消费）。

    每个键必须是有效的 ``target_kind``，且引用的每个服务商
    （``primary`` + ``fallback``）都必须是本工作区已知且已启用的服务商，
    否则返回 ``422``。存储在
    ``workspace_capabilities.features_json.routing_overrides`` 下，形状为
    :func:`divine_mcp.routing.resolve_provider` 消费的 ``{primary, fallback}``。
    """
    valid_kinds = {tk.value for tk in TargetKind}
    known = await _known_provider_names(session, ctx.workspace_id)
    new_overrides: dict[str, dict[str, str | None]] = {}
    for key, rule in body.overrides.items():
        if key not in valid_kinds:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "INVALID_TARGET_KIND", "message": f"unknown target_kind {key!r}"},
            )
        for name in (rule.primary, rule.fallback):
            if name is not None and name not in known:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "code": "MCP_PROVIDER_NOT_REGISTERED",
                        "message": f"provider {name!r} is not a known enabled provider",
                    },
                )
        new_overrides[key] = {"primary": rule.primary, "fallback": rule.fallback}

    repo = WorkspaceCapabilityRepo(session)
    cap = await repo.get(ctx.workspace_id)
    features = dict(cap.features_json) if cap else {}
    features["routing_overrides"] = new_overrides
    await repo.upsert(
        ctx.workspace_id,
        autonomy=AutonomyLevel(cap.autonomy_level) if cap else AutonomyLevel.MANUAL,
        features=features,
    )
    await session.commit()
    return McpRoutingResponse(items=_routing_items(new_overrides))
