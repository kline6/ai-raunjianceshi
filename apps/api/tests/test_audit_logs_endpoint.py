"""测试 ``GET /api/v1/audit-logs`` 用例（M1d-27）。

涵盖游标分页、管理员门禁的工作区审计日志端点（docs/API.md §146-158）。测试矩阵镜像计划-05b § M1d-27 用例：

* 空工作区 → 空页面，无游标
* 多页游标分页 — 每页精确25行 / 每页大小10
* 动作通配符 ``integration.*`` 过滤
* ``resource_type`` 精确过滤
* ``user_id`` 精确过滤
* ``from`` / ``to`` 日期范围
* 跨工作区隔离（管理员在WS-A不能看到WS-B的行）
* QA成员身份 → 403
* ``limit`` > 200 → 400 INVALID_LIMIT
* 无效游标 → 400 INVALID_CURSOR
* 中分页插入下的复合游标稳定性
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from divine_db.models.audit import AuditLog
from divine_shared.domain.enums import Role

if TYPE_CHECKING:
    from api_harness import ApiDb
    from divine_db.models.user import User
    from divine_db.models.workspace import Workspace


# ---- 辅助函数 -----------------------------------------------------------------


async def _admin_workspace(api_db: ApiDb, user: User, *, slug: str) -> Workspace:
    """用用户作为管理员（审计列表角色门禁）初始化工作区。"""
    ws = await api_db.seed_workspace(slug=slug, name=slug)
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.ADMIN)
    return ws


def _audit_rows(
    ws_id: str,
    *,
    count: int,
    base_ts: datetime,
    action: str = "case.updated",
    resource_type: str = "test_case",
    user_id: uuid.UUID | None = None,
) -> list[AuditLog]:
    """构建 N 条审计记录，其 ``created_at`` 严格递减1秒。

    游标分页假设 ``(created_at, id)`` 严格排序，因此固定不同的时间戳保持测试在不同数据库时钟下的一致性。
    """
    return [
        AuditLog(
            workspace_id=ws_id,
            action=action,
            resource_type=resource_type,
            resource_id=f"res_{i:03d}",
            user_id=user_id,
            created_at=base_ts + timedelta(seconds=i),
        )
        for i in range(count)
    ]


# ---- 测试 -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_audit_logs_empty_workspace_returns_no_items_or_cursor(
    api_db: ApiDb,
) -> None:
    user = await api_db.seed_user(email="audit-empty@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-empty-ws")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"items": [], "next_cursor": None}


@pytest.mark.asyncio
async def test_get_audit_logs_cursor_pagination_3_pages(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-pag@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-pag-ws")
    base = datetime(2026, 5, 30, 12, 0, 0, tzinfo=UTC)
    await api_db.add_all(_audit_rows(ws.id, count=25, base_ts=base))

    async with api_db.client(user) as c:
        first = await c.get("/api/v1/audit-logs?limit=10", headers={"X-Workspace-Id": ws.id})
        assert first.status_code == 200
        first_body = first.json()
        assert len(first_body["items"]) == 10
        assert first_body["next_cursor"] is not None
        # 第一页中最新的排序：`res_024` 最先，`res_015` 最后。
        assert first_body["items"][0]["resourceId"] == "res_024"
        assert first_body["items"][-1]["resourceId"] == "res_015"

        second = await c.get(
            f"/api/v1/audit-logs?limit=10&cursor={first_body['next_cursor']}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 200
        second_body = second.json()
        assert len(second_body["items"]) == 10
        assert second_body["next_cursor"] is not None
        assert second_body["items"][0]["resourceId"] == "res_014"
        assert second_body["items"][-1]["resourceId"] == "res_005"

        third = await c.get(
            f"/api/v1/audit-logs?limit=10&cursor={second_body['next_cursor']}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert third.status_code == 200
        third_body = third.json()
        assert len(third_body["items"]) == 5
        assert third_body["next_cursor"] is None
        assert third_body["items"][0]["resourceId"] == "res_004"
        assert third_body["items"][-1]["resourceId"] == "res_000"

    # 端到端测试：每行在 3 页中恰好出现一次。
    all_ids = (
        [r["resourceId"] for r in first_body["items"]]
        + [r["resourceId"] for r in second_body["items"]]
        + [r["resourceId"] for r in third_body["items"]]
    )
    assert len(all_ids) == 25
    assert len(set(all_ids)) == 25


@pytest.mark.asyncio
async def test_get_audit_logs_action_glob_integration_star(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-glob@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-glob-ws")
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="integration.created",
                resource_type="integration",
                resource_id="int_1",
            ),
            AuditLog(
                workspace_id=ws.id,
                action="integration.updated",
                resource_type="integration",
                resource_id="int_1",
            ),
            AuditLog(
                workspace_id=ws.id,
                action="defect.created",
                resource_type="defect",
                resource_id="def_1",
            ),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/audit-logs?action=integration.*",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    actions = {r["action"] for r in resp.json()["items"]}
    assert actions == {"integration.created", "integration.updated"}


@pytest.mark.asyncio
async def test_get_audit_logs_resource_type_exact_filter(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-rt@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-rt-ws")
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_1",
            ),
            AuditLog(
                workspace_id=ws.id,
                action="defect.updated",
                resource_type="defect",
                resource_id="def_1",
            ),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/audit-logs?resource_type=defect",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    rows = resp.json()["items"]
    assert [r["resourceType"] for r in rows] == ["defect"]


@pytest.mark.asyncio
async def test_get_audit_logs_user_id_exact_filter(api_db: ApiDb) -> None:
    actor = await api_db.seed_user(email="audit-uid-actor@example.com")
    other = await api_db.seed_user(email="audit-uid-other@example.com")
    ws = await _admin_workspace(api_db, actor, slug="audit-uid-ws")
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_self",
                user_id=actor.id,
            ),
            AuditLog(
                workspace_id=ws.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_other",
                user_id=other.id,
            ),
            AuditLog(
                workspace_id=ws.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_system",
                user_id=None,
            ),
        ]
    )
    async with api_db.client(actor) as c:
        resp = await c.get(
            f"/api/v1/audit-logs?user_id={actor.id}",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    rows = resp.json()["items"]
    assert [r["resourceId"] for r in rows] == ["tc_self"]
    assert rows[0]["userId"] == str(actor.id)
    assert rows[0]["userEmail"] == "audit-uid-actor@example.com"


@pytest.mark.asyncio
async def test_get_audit_logs_from_to_date_range(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-date@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-date-ws")
    base = datetime(2026, 5, 30, 0, 0, 0, tzinfo=UTC)
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="case.updated",
                resource_type="test_case",
                resource_id=f"tc_{i}",
                created_at=base + timedelta(days=i),
            )
            for i in range(5)
        ]
    )
    # 窗口覆盖天数 1、2、3 —— 两端均包含。传入 `httpx` params 关键字参数以确保 `+00:00` 通过 URL 编码（原始的 `+` 在查询字符串中被视为空格）。
    # 通过 ``httpx`` params 关键字参数传递，确保 ``+00:00`` 能够幸免于 URL 编码（原始 ``+``）
    # 构造一个过去时间戳的游标 —— 仓库将为该空的工作区简单地生成零行。
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/audit-logs",
            params={
                "from": (base + timedelta(days=1)).isoformat(),
                "to": (base + timedelta(days=3)).isoformat(),
            },
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 200
    ids = sorted(r["resourceId"] for r in resp.json()["items"])
    assert ids == ["tc_1", "tc_2", "tc_3"]


@pytest.mark.asyncio
async def test_get_audit_logs_cross_workspace_isolation(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-iso@example.com")
    ws_a = await _admin_workspace(api_db, user, slug="audit-iso-a")
    ws_b = await api_db.seed_workspace(slug="audit-iso-b", name="WS B")
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws_a.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_a",
            ),
            AuditLog(
                workspace_id=ws_b.id,
                action="case.updated",
                resource_type="test_case",
                resource_id="tc_b",
            ),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": ws_a.id})
    assert resp.status_code == 200
    rows = resp.json()["items"]
    assert [r["resourceId"] for r in rows] == ["tc_a"]


@pytest.mark.asyncio
async def test_get_audit_logs_qa_role_returns_403(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-qa@example.com")
    # ``member_workspace`` 默认种子为 QA。
    ws = await api_db.member_workspace(user, slug="audit-qa-ws")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_get_audit_logs_viewer_role_returns_403(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-viewer@example.com")
    ws = await api_db.seed_workspace(slug="audit-viewer-ws", name="audit-viewer-ws")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.VIEWER)
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_get_audit_logs_owner_role_allowed(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-owner@example.com")
    ws = await api_db.seed_workspace(slug="audit-owner-ws", name="audit-owner-ws")
    await api_db.seed_membership(workspace_id=ws.id, user_id=user.id, role=Role.OWNER)
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_get_audit_logs_limit_above_max_returns_400(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-lim@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-lim-ws")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs?limit=500", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 400
    assert "limit" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_get_audit_logs_malformed_cursor_returns_400(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-cur@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-cur-ws")
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/audit-logs?cursor=not-a-valid-base64-json",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_get_audit_logs_cross_workspace_cursor_returns_empty_page(
    api_db: ApiDb,
) -> None:
    """干净解码但来自另一个工作区的游标是安全的。

    repo查询范围限制在调用者的工区，即使游标 ``(created_at, id)`` 键值对有效，也不会泄露外部分区 — 响应为空页面，``next_cursor=None``。
    """
    user = await api_db.seed_user(email="audit-curiso@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-curiso-ws")
    # 中间分页插入：一个带有 NOW() 写入的新行（在基础之后 15 秒）。
    # 为空的工作区生成零行。
    cursor_payload = b'{"ts":"2026-05-30T00:00:00+00:00","id":"forged_from_other_ws"}'
    cursor = base64.urlsafe_b64encode(cursor_payload).decode()
    async with api_db.client(user) as c:
        resp = await c.get(f"/api/v1/audit-logs?cursor={cursor}", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    assert resp.json() == {"items": [], "next_cursor": None}


@pytest.mark.asyncio
async def test_get_audit_logs_cursor_stable_under_mid_pagination_inserts(
    api_db: ApiDb,
) -> None:
    """在第1页之后插入新行不应重复或跳过第2页行。

    键集游标编码 ``(created_at, id)``；新行具有更晚的 ``created_at``，因此出现在假设的“第0页”上，而不是第2页。
    """
    user = await api_db.seed_user(email="audit-stable@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-stable-ws")
    # 远古时期的种子确保服务器默认的``NOW()``在较晚到达时明确地*在*每个已播种行的``created_at``之后。
    # arrival 是明确地在每个种子行的 ``created_at`` 之后。
    base = datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC)
    await api_db.add_all(_audit_rows(ws.id, count=15, base_ts=base))

    async with api_db.client(user) as c:
        first = await c.get("/api/v1/audit-logs?limit=10", headers={"X-Workspace-Id": ws.id})
        assert first.status_code == 200
        page1_ids = [r["resourceId"] for r in first.json()["items"]]
        cursor = first.json()["next_cursor"]
        assert cursor is not None

        # 测试严格的``(created_at, id) < cursor``谓词。
        # 测试严格的 ``(created_at, id) < cursor`` 预测条件。
        await api_db.add_all(
            [
                AuditLog(
                    workspace_id=ws.id,
                    action="case.updated",
                    resource_type="test_case",
                    resource_id="late_arrival",
                )
            ]
        )

        second = await c.get(
            f"/api/v1/audit-logs?limit=10&cursor={cursor}",
            headers={"X-Workspace-Id": ws.id},
        )
        assert second.status_code == 200
        page2_ids = [r["resourceId"] for r in second.json()["items"]]

    # Page 2 返回原始尾部（5 行），并不包括最新的条目。
    # arrival，因为游标将其固定在第 page-1 的最后一项之前的行上。
    assert "late_arrival" not in page1_ids
    assert "late_arrival" not in page2_ids
    assert set(page1_ids).isdisjoint(set(page2_ids))
    assert len(page2_ids) == 5


@pytest.mark.asyncio
async def test_get_audit_logs_invalid_user_id_returns_400(api_db: ApiDb) -> None:
    user = await api_db.seed_user(email="audit-uidbad@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-uidbad-ws")
    async with api_db.client(user) as c:
        resp = await c.get(
            "/api/v1/audit-logs?user_id=not-a-uuid",
            headers={"X-Workspace-Id": ws.id},
        )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_get_audit_logs_membership_required_returns_403(api_db: ApiDb) -> None:
    """没有成员行，``require_workspace_membership`` 将调用返回403。"""
    user = await api_db.seed_user(email="audit-nomember@example.com")
    other = await api_db.seed_workspace(slug="audit-nomember-other", name="Other")
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs", headers={"X-Workspace-Id": other.id})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_get_audit_logs_action_glob_question_mark_single_char(
    api_db: ApiDb,
) -> None:
    """``?`` 通配符映射到单字符SQL ``_`` — 精确匹配一个字符。"""
    user = await api_db.seed_user(email="audit-q@example.com")
    ws = await _admin_workspace(api_db, user, slug="audit-q-ws")
    await api_db.add_all(
        [
            AuditLog(
                workspace_id=ws.id,
                action="case.a",
                resource_type="test_case",
                resource_id="r1",
            ),
            AuditLog(
                workspace_id=ws.id,
                action="case.bb",
                resource_type="test_case",
                resource_id="r2",
            ),
        ]
    )
    async with api_db.client(user) as c:
        resp = await c.get("/api/v1/audit-logs?action=case.?", headers={"X-Workspace-Id": ws.id})
    assert resp.status_code == 200
    actions = {r["action"] for r in resp.json()["items"]}
    assert actions == {"case.a"}
