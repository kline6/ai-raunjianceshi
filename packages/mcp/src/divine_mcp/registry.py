"""每工作区的 MCP 服务商目录。

对每个工作区，我们维护一份 ``name -> McpProviderConfig`` 的内存字典，
以三个内置服务商（api-http-mcp、playwright-mcp、
postgres-mcp）为种子，然后被数据库里的自定义行
（:class:`divine_db.repositories.mcp_providers.McpProviderRepo`）覆盖。

用户行按 ``name`` 覆盖内置项，于是注册了自己的
``playwright-mcp`` 行（钉到私有 MCP 镜像）的工作区，会胜过内置的
``npx -y @playwright/mcp@latest``。

注册表可变但非线程安全 —— 调用方（runner / API）每进程持有
一个 ``McpRegistry``，并在自己的锁下按工作区刷新。

"""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from divine_mcp.errors import McpProviderUnavailable
from divine_mcp.models import McpProviderConfig, McpTransport
from divine_mcp.providers.builtin_specs import BUILTIN_SPECS

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.mcp_provider import McpProvider

log = structlog.get_logger(__name__)


# 把落盘的 ``mcp_transport`` Postgres ENUM（stdio / sse / ws）映射到
# 更丰富的客户端 McpTransport 枚举。DB 层从不持久化 IN_PROCESS，
# 因为该传输仅用于内置打包。
_TRANSPORT_MAP: dict[str, McpTransport] = {
    "stdio": McpTransport.STDIO,
    "sse": McpTransport.SSE,
    "ws": McpTransport.WS,
}


def _row_to_config(row: McpProvider) -> McpProviderConfig:
    """把持久化的 ``McpProvider`` 行转成内存配置。

    存在时从 ``config_json`` 读取簿记旋钮（max_sessions /
    idle_ttl_seconds / *_timeout），于是管理员无需 Alembic
    迁移即可调优连接池。

    """
    cfg = row.config_json or {}
    transport_value = row.transport.value if hasattr(row.transport, "value") else str(row.transport)
    return McpProviderConfig(
        id=row.id,
        workspace_id=row.workspace_id,
        name=row.name,
        kind=row.kind,
        transport=_TRANSPORT_MAP.get(transport_value, McpTransport.STDIO),
        endpoint=row.endpoint or "",
        command=list(cfg.get("command", [])),
        env=dict(cfg.get("env", {})),
        config_json={k: v for k, v in cfg.items() if k not in {"command", "env"}},
        is_default_for_target={k: bool(v) for k, v in (row.is_default_for_target or {}).items()},
        max_sessions=int(cfg.get("max_sessions", 4)),
        idle_ttl_seconds=int(cfg.get("idle_ttl_seconds", 60)),
        spawn_timeout_seconds=float(cfg.get("spawn_timeout_seconds", 10.0)),
        call_timeout_seconds=float(cfg.get("call_timeout_seconds", 30.0)),
    )


class McpRegistry:
    """按工作区作用域的内存服务商目录。"""

    def __init__(self) -> None:
        self._by_workspace: dict[str, dict[str, McpProviderConfig]] = {}

    async def load_for_workspace(
        self,
        session: AsyncSession,
        workspace_id: str,
    ) -> None:
        """从数据库刷新 ``workspace_id`` 的缓存目录。

        以内置服务商为种子（workspace_id 重新归属目标
        工作区），然后按 ``name`` 覆盖自定义行。

        """
        from divine_db.repositories.mcp_providers import McpProviderRepo  # 延迟导入

        repo = McpProviderRepo(session)
        rows = await repo.list_by_workspace(workspace_id)
        providers: dict[str, McpProviderConfig] = {
            spec.name: spec.model_copy(update={"workspace_id": workspace_id})
            for spec in BUILTIN_SPECS
        }
        for row in rows:
            providers[row.name] = _row_to_config(row)
        self._by_workspace[workspace_id] = providers
        log.info(
            "mcp.registry.loaded",
            workspace_id=workspace_id,
            count=len(providers),
            custom=len(rows),
        )

    def register_builtin(self, workspace_id: str) -> None:
        """只用内置服务商为工作区目录播种（不查数据库）。

        供测试以及希望内置服务商可用但不持久化自定义行的
        代码路径使用（例如一次性 CI 执行）。

        """
        self._by_workspace[workspace_id] = {
            spec.name: spec.model_copy(update={"workspace_id": workspace_id})
            for spec in BUILTIN_SPECS
        }

    def register_provider(self, workspace_id: str, provider: McpProviderConfig) -> None:
        """为 ``workspace_id`` 注册或覆盖一份内存服务商配置。"""
        if workspace_id not in self._by_workspace:
            self._by_workspace[workspace_id] = {}
        self._by_workspace[workspace_id][provider.name] = provider
        if provider.id != provider.name:
            self._by_workspace[workspace_id][provider.id] = provider

    def get(self, workspace_id: str, name: str) -> McpProviderConfig:
        """返回 ``workspace_id`` 中 ``name`` 的服务商配置。

        Raises:
            McpProviderUnavailable: 工作区未加载或名字未注册。

        """
        by_workspace = self._by_workspace.get(workspace_id, {})
        if name in by_workspace:
            return by_workspace[name]
        if name.startswith("builtin:"):
            stripped = name[len("builtin:") :]
            if stripped in by_workspace:
                return by_workspace[stripped]
        for p in by_workspace.values():
            if p.id == name:
                return p
        raise McpProviderUnavailable(f"unknown provider {name!r} for workspace {workspace_id!r}")

    def list_for_workspace(self, workspace_id: str) -> list[McpProviderConfig]:
        """列出当前为 ``workspace_id`` 注册的每个服务商。"""
        return list(self._by_workspace.get(workspace_id, {}).values())

    @property
    def workspace_ids(self) -> list[str]:
        """已加载目录的工作区（供健康监视器使用）。"""
        return list(self._by_workspace.keys())
