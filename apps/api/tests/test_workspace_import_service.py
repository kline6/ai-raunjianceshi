"""针对WorkspaceImportService存档解析+外键重映射的测试（M4-30）。

完整的数据库往返测试由API集成测试集覆盖；这里我们覆盖模式验证、存档解析失败以及通过模拟会话记录`add`调用的ID-重映射逻辑（无需数据库）。
"""

from __future__ import annotations

import io
import json
import tarfile

import pytest
from divine_api.services.workspace_import_service import (
    SUPPORTED_SCHEMA,
    WorkspaceImportError,
    WorkspaceImportService,
    _read_bundle,
)
from divine_db.models.project import Project, Suite


def _archive(bundle: dict[str, object]) -> bytes:
    entities = json.dumps(bundle).encode("utf-8")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("entities.json")
        info.size = len(entities)
        tar.addfile(info, io.BytesIO(entities))
    return buf.getvalue()


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, instance: object) -> None:
        self.added.append(instance)


def test_read_bundle_rejects_non_tar() -> None:
    with pytest.raises(WorkspaceImportError):
        _read_bundle(b"not a tarball")


def test_read_bundle_parses_entities() -> None:
    bundle = _read_bundle(_archive({"schema_version": SUPPORTED_SCHEMA, "projects": []}))
    assert bundle["schema_version"] == SUPPORTED_SCHEMA


def test_restore_remaps_parent_fks() -> None:
    svc = WorkspaceImportService(_FakeSession(), user_id="00000000-0000-0000-0000-000000000001")  # type: ignore[arg-type]
    proj_rows = [{"id": "old_p1", "workspace_id": "old_ws", "slug": "web", "name": "Web"}]
    proj_map = svc._restore(Project, proj_rows, {"workspace_id": "new_ws"})
    assert len(proj_map) == 1
    new_pid = proj_map["old_p1"]

    suite_rows = [{"id": "old_s1", "project_id": "old_p1", "slug": "smoke", "name": "Smoke"}]
    suite_map = svc._restore(Suite, suite_rows, {"project_id": proj_map})
    assert len(suite_map) == 1
    # 创建的测试集指向重新映射的项目ID
    created_suites = [o for o in svc._session.added if isinstance(o, Suite)]  # type: ignore[attr-defined]
    assert created_suites[0].project_id == new_pid


def test_restore_skips_orphan_rows() -> None:
    svc = WorkspaceImportService(_FakeSession(), user_id="00000000-0000-0000-0000-000000000001")  # type: ignore[arg-type]
    # 测试集引用的项目ID不在映射中 → 跳过
    suite_map = svc._restore(
        Suite, [{"id": "s1", "project_id": "missing", "name": "X", "slug": "x"}], {"project_id": {}}
    )
    assert suite_map == {}
