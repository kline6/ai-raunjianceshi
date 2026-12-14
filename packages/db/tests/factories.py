"""仓储测试用的朴素异步工厂辅助函数。

Polyfactory/factory-boy 会引入一个依赖和一套我们的 M1a 并不需要的
异步会话管线 —— 这些辅助函数更简单：每个 ``make_*`` 针对传入的
``AsyncSession`` 构建一行持久化记录（flush 而不 commit，于是
每测试回滚仍能隔离一切）。

``public_id`` 值用 ``f"TC-{randint}"`` 风格的占位符生成；
真正按工作区的序列在 Task 8 到来。

"""

from __future__ import annotations

import random
import uuid

from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.ids import new_id
from divine_db.models.audit import AuditLog
from divine_db.models.case import CaseTag, TestCase
from divine_db.models.defect import Defect
from divine_db.models.document import Document
from divine_db.models.integration import Integration
from divine_db.models.llm_config import LLMConfig
from divine_db.models.mcp_provider import McpProvider
from divine_db.models.project import Project, Suite
from divine_db.models.requirement import Requirement
from divine_db.models.run import Run, RunStep
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_shared.domain.enums import (
    AutonomyLevel,
    CaseSource,
    DefectStatus,
    DocumentKind,
    IntegrationKind,
    McpTransport,
    Role,
    RunStatus,
    RunTrigger,
    Severity,
    StepOutcome,
)


def _pub(prefix: str) -> str:
    return f"{prefix}-{random.randint(10000, 99999)}"


async def make_user(session: AsyncSession, *, name: str = "User") -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"u-{new_id()}@example.com",
        hashed_password="x",
        is_active=True,
        is_superuser=False,
        is_verified=True,
        name=name,
    )
    session.add(user)
    await session.flush()
    return user


async def make_workspace(session: AsyncSession, *, name: str = "WS") -> Workspace:
    ws = Workspace(slug=f"ws-{new_id()}", name=name)
    session.add(ws)
    await session.flush()
    return ws


async def make_membership(
    session: AsyncSession,
    *,
    workspace: Workspace,
    user: User,
    role: Role = Role.QA,
) -> Membership:
    m = Membership(workspace_id=workspace.id, user_id=user.id, role=role)
    session.add(m)
    await session.flush()
    return m


async def make_project(
    session: AsyncSession, *, workspace: Workspace, name: str = "Proj"
) -> Project:
    project = Project(workspace_id=workspace.id, slug=f"p-{new_id()}", name=name)
    session.add(project)
    await session.flush()
    return project


async def make_suite(session: AsyncSession, *, project: Project, name: str = "Suite") -> Suite:
    suite = Suite(project_id=project.id, name=name)
    session.add(suite)
    await session.flush()
    return suite


async def make_test_case(
    session: AsyncSession,
    *,
    suite: Suite,
    name: str = "Case",
    source: CaseSource = CaseSource.MANUAL,
    tags: list[str] | None = None,
) -> TestCase:
    case = TestCase(
        suite_id=suite.id,
        public_id=_pub("TC"),
        name=name,
        source=source,
    )
    session.add(case)
    await session.flush()
    if tags:
        for tag in tags:
            session.add(CaseTag(case_id=case.id, tag=tag))
        await session.flush()
    return case


async def make_requirement(
    session: AsyncSession, *, project: Project, title: str = "Req"
) -> Requirement:
    req = Requirement(project_id=project.id, public_id=_pub("REQ"), title=title)
    session.add(req)
    await session.flush()
    return req


async def make_run(
    session: AsyncSession,
    *,
    project: Project,
    name: str = "Run",
    status: RunStatus = RunStatus.QUEUED,
    branch: str | None = None,
    env: str = "staging",
) -> Run:
    run = Run(
        public_id=_pub("R"),
        project_id=project.id,
        name=name,
        trigger=RunTrigger.MANUAL,
        status=status,
        branch=branch,
        env=env,
    )
    session.add(run)
    await session.flush()
    return run


async def make_run_step(
    session: AsyncSession,
    *,
    run: Run,
    case: TestCase,
    step_order: int,
    outcome: StepOutcome,
) -> RunStep:
    rs = RunStep(run_id=run.id, case_id=case.id, step_order=step_order, outcome=outcome)
    session.add(rs)
    await session.flush()
    return rs


async def make_defect(
    session: AsyncSession,
    *,
    workspace: Workspace,
    title: str = "Defect",
    severity: Severity = Severity.HIGH,
    status: DefectStatus = DefectStatus.OPEN,
    component: str | None = None,
) -> Defect:
    defect = Defect(
        public_id=_pub("D"),
        workspace_id=workspace.id,
        title=title,
        severity=severity,
        status=status,
        component=component,
        created_by="tester",
    )
    session.add(defect)
    await session.flush()
    return defect


async def make_audit_log(
    session: AsyncSession,
    *,
    workspace: Workspace,
    action: str,
    resource_id: str,
    resource_type: str = "defect",
) -> AuditLog:
    log = AuditLog(
        workspace_id=workspace.id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
    )
    session.add(log)
    await session.flush()
    return log


async def make_integration(
    session: AsyncSession,
    *,
    workspace: Workspace,
    kind: IntegrationKind = IntegrationKind.GITHUB,
    name: str = "Integration",
) -> Integration:
    integration = Integration(workspace_id=workspace.id, kind=kind, name=name, config={})
    session.add(integration)
    await session.flush()
    return integration


async def make_document(
    session: AsyncSession,
    *,
    workspace: Workspace,
    kind: DocumentKind = DocumentKind.PRD,
    title: str = "Doc",
) -> Document:
    doc = Document(
        workspace_id=workspace.id,
        kind=kind,
        source="file://doc.md",
        title=title,
        content_hash=new_id(),
    )
    session.add(doc)
    await session.flush()
    return doc


async def make_llm_config(
    session: AsyncSession,
    *,
    workspace: Workspace,
    provider: str = "anthropic",
    model: str = "claude",
    is_active: bool = False,
) -> LLMConfig:
    cfg = LLMConfig(workspace_id=workspace.id, provider=provider, model=model, is_active=is_active)
    session.add(cfg)
    await session.flush()
    return cfg


async def make_mcp_provider(
    session: AsyncSession,
    *,
    workspace: Workspace,
    name: str = "playwright-mcp",
    kind: str = "playwright",
) -> McpProvider:
    provider = McpProvider(
        workspace_id=workspace.id,
        name=name,
        kind=kind,
        endpoint="stdio://playwright",
        transport=McpTransport.STDIO,
    )
    session.add(provider)
    await session.flush()
    return provider


async def make_workspace_capability(
    session: AsyncSession,
    *,
    workspace: Workspace,
    autonomy: AutonomyLevel = AutonomyLevel.MANUAL,
) -> WorkspaceCapability:
    cap = WorkspaceCapability(workspace_id=workspace.id, autonomy_level=autonomy, features_json={})
    session.add(cap)
    await session.flush()
    return cap
