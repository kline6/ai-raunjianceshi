"""WorkspaceImportService——从导出归档恢复/克隆工作区（M4-30）。

M4-29 导出任务的对应物。接受 ``export_workspace`` 产出的
``workspace-*.tar.gz``，并把*结构化测试资产*重建进一个
由导入用户拥有的全新工作区：

    projects → suites → test_cases → test_steps → requirements

刻意**不**导入（运行态 / 敏感数据）：

* runs / defects——运行历史与具体环境相关；新工作区
  从干净状态开始。
* integrations / llm 配置 / mcp 服务商——它们携带导出时已被
  REDACT 的密钥，因此必须手工重新录入（规格要求）。

安全性：

* schema 版本兼容性按 :data:`SUPPORTED_SCHEMA` 检查——不匹配
  即 400，绝不产生部分导入。
* 每一行都铸造新 id；父外键经 id 映射重映射，
  使导入后的树内部一致且无冲突。
* 行在每张表内按 ``public_id`` 去重，使携带重复项的畸形归档
  无法在导入中途违反唯一性约束。
"""

from __future__ import annotations

import io
import json
import tarfile
from typing import TYPE_CHECKING, Any
from uuid import UUID

from divine_db.ids import new_id
from divine_db.models.case import TestCase, TestStep
from divine_db.models.project import Project, Suite
from divine_db.models.requirement import Requirement
from divine_db.models.tenancy import Membership
from divine_db.models.workspace import Workspace
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

SUPPORTED_SCHEMA = "1.0"

# 永不逐字复制的列：服务端管理、身份标识，或密钥。
_SKIP_COLUMNS = frozenset({"id", "created_at", "updated_at", "deleted_at"})


class WorkspaceImportError(Exception):
    """归档不可读 / 不兼容时抛出（→ HTTP 400）。"""


class WorkspaceImportService:
    """从导出归档把工作区树重建到一个新工作区。"""

    def __init__(self, session: AsyncSession, *, user_id: str) -> None:
        self._session = session
        self._user_id = user_id

    async def import_archive(self, tar_bytes: bytes) -> Workspace:
        """解析 + 校验归档并创建新工作区。返回该工作区。"""
        bundle = _read_bundle(tar_bytes)
        schema = str(bundle.get("schema_version", ""))
        if schema != SUPPORTED_SCHEMA:
            raise WorkspaceImportError(
                f"unsupported schema_version {schema!r} (expected {SUPPORTED_SCHEMA})"
            )

        ws_meta = bundle.get("workspace") or {}
        workspace = Workspace(
            id=new_id(),
            slug=f"imported-{new_id()[:8]}",
            name=f"{ws_meta.get('name', 'Imported workspace')} (imported)",
            region=str(ws_meta.get("region", "ap-southeast-1")),
        )
        self._session.add(workspace)
        self._session.add(
            Membership(
                workspace_id=workspace.id,
                user_id=UUID(self._user_id),
                role=Role.OWNER,
            )
        )
        await self._session.flush()

        proj_map = self._restore(
            Project, bundle.get("projects", []), {"workspace_id": workspace.id}
        )
        suite_map = self._restore(Suite, bundle.get("suites", []), {"project_id": proj_map})
        case_map = self._restore(
            TestCase,
            bundle.get("test_cases", []),
            {"suite_id": suite_map, "workspace_id": workspace.id},
        )
        self._restore(TestStep, bundle.get("test_steps", []), {"case_id": case_map})
        self._restore(Requirement, bundle.get("requirements", []), {"project_id": proj_map})

        await self._session.flush()
        return workspace

    def _restore(
        self,
        model: type[object],
        rows: list[dict[str, Any]],
        fk_remap: dict[str, str | dict[str, str]],
    ) -> dict[str, str]:
        """把 ``rows`` 作为 ``model`` 插入，分配新 id 并重映射外键。返回旧→新 id 映射。

                ``fk_remap`` 把列名映射为字面值（例如新的
                工作区 id）或 id 映射字典（旧父 id → 新父 id）。其父 id
                不在映射中的行会被跳过（孤儿）。
        """
        columns = {c.key for c in model.__table__.columns}  # type: ignore[attr-defined]
        id_map: dict[str, str] = {}
        seen_public: set[str] = set()
        for raw in rows:
            old_id = str(raw.get("id", ""))
            public_id = raw.get("public_id")
            if isinstance(public_id, str):
                if public_id in seen_public:
                    continue
                seen_public.add(public_id)

            kwargs: dict[str, Any] = {}
            skip_row = False
            for key, value in raw.items():
                if key in _SKIP_COLUMNS or key.endswith("_encrypted") or key not in columns:
                    continue
                if key in fk_remap:
                    target = fk_remap[key]
                    if isinstance(target, dict):
                        mapped = target.get(str(value))
                        if mapped is None:
                            skip_row = True
                            break
                        kwargs[key] = mapped
                    else:
                        kwargs[key] = target
                    continue
                # 丢弃我们不导入的悬空交叉引用（例如项目的
                # ``gating_suite_id`` 稍后才解析）——把它们置空。
                if key.endswith("_id") and key not in columns:
                    continue
                kwargs[key] = value
            if skip_row:
                continue
            # 即使归档行缺少该列，也要应用 fk_remap 的字面值
            # （例如新的工作区 id）——旧归档早于
            # ``test_cases.workspace_id``（blocker #3），因此必须在此强制写入。
            for remap_key, remap_target in fk_remap.items():
                if not isinstance(remap_target, dict) and remap_key not in kwargs:
                    kwargs[remap_key] = remap_target
            new_row_id = new_id()
            kwargs["id"] = new_row_id
            # 把我们尚不能保证的表内前向引用置空。
            if "gating_suite_id" in kwargs:
                kwargs["gating_suite_id"] = None
            self._session.add(model(**kwargs))
            if old_id:
                id_map[old_id] = new_row_id
        return id_map


def _read_bundle(tar_bytes: bytes) -> dict[str, Any]:
    """从 gz tar 归档中提取 + 解析 ``entities.json``。"""
    try:
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tar:
            member = tar.extractfile("entities.json")
            if member is None:
                raise WorkspaceImportError("archive missing entities.json")
            data = member.read()
    except tarfile.TarError as exc:
        raise WorkspaceImportError(f"unreadable archive: {exc}") from exc
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError as exc:
        raise WorkspaceImportError(f"malformed entities.json: {exc}") from exc
    if not isinstance(parsed, dict):
        raise WorkspaceImportError("entities.json is not an object")
    return parsed
