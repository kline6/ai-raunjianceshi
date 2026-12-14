"""示例零售 seed 脚本（docs/DATA_MODEL.md §11, Task 9）。

幂等、工厂支撑的播种器。重复执行是安全的 —— 每个 ``ensure_*``
方法都会先按稳定的自然键查行再插入，因此首次运行之后行数与
内容都会收敛。

CLI::

    DIVINE_DATABASE_URL=postgresql+asyncpg://... \
    DIVINE_ENCRYPTION_KEY=$(base64 -i ...) \
    uv run python -m divine_db.seed

该脚本写入：

* 1 个工作区（``example-retail``）
* 3 个用户（张敏 owner、赵磊 admin、孙浩 QA）+ 3 条成员关系，密码 ``admin123``
* 1 个项目（``ecommerce-web``）、4 个测试集
* 18 条测试用例（混合 ``CaseSource``），每条 3-5 步
* 5 次执行（2 PASS、2 FAIL、1 ERROR），失败项带步骤与产物
* 3 个缺陷（CRITICAL/HIGH/MEDIUM，OPEN/IN_PROGRESS/RESOLVED）
* 6 条需求（一条未关联 → 就绪阻塞项）
* 9 个集成（已连接/未连接混合，含加密密钥）
* 2 个 MCP 服务商（playwright + api）
* 1 个未激活的 LLMConfig（provider=none，默认 ZERO 层级）
* 1 个 WorkspaceCapability（ZERO / MANUAL）
* 1 个 PromptVersion（v1/generate-from-prd 1.0.0）

"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from fastapi_users.password import PasswordHelper
from sqlalchemy import select
from divine_shared.domain.enums import (
    ArtifactKind,
    AutonomyLevel,
    CaseSource,
    CaseStatus,
    DefectStatus,
    DiagnosisKind,
    IntegrationKind,
    McpTransport,
    Priority,
    Role,
    RunStatus,
    RunTrigger,
    Severity,
    StepOutcome,
    TargetKind,
)

from divine_db.engine import lifespan_engine
from divine_db.models.case import CaseTag, TestCase, TestStep
from divine_db.models.defect import Defect
from divine_db.models.integration import Integration
from divine_db.models.llm_config import LLMConfig
from divine_db.models.mcp_provider import McpProvider
from divine_db.models.project import Project, Suite
from divine_db.models.prompt_version import PromptVersion
from divine_db.models.requirement import Requirement, RequirementLink
from divine_db.models.run import Artifact, Run, RunStep
from divine_db.models.tenancy import Membership
from divine_db.models.user import User
from divine_db.models.workspace import Workspace
from divine_db.models.workspace_capability import WorkspaceCapability
from divine_db.repositories.defects import DefectCreate, DefectRepo
from divine_db.repositories.requirements import RequirementCreate, RequirementRepo
from divine_db.repositories.runs import RunCreate, RunRepo
from divine_db.repositories.test_cases import TestCaseCreate, TestCaseRepo

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession


# --- 常量 --------------------------------------------------------------------

WORKSPACE_SLUG: Final = "example-retail"
WORKSPACE_NAME: Final = "示例零售"
PROJECT_SLUG: Final = "ecommerce-web"
PROJECT_NAME: Final = "E-commerce Web"
DEV_PASSWORD: Final = "admin123"

# 测试集名称 + 展示顺序（Suite 在项目内以 name 为键）。
_SUITE_SPECS: Final[tuple[tuple[str, int], ...]] = (
    ("Auth", 0),
    ("Checkout", 1),
    ("Catalog", 2),
    ("Admin", 3),
)


@dataclass(frozen=True)
class _UserSpec:
    email: str
    name: str
    role: Role


_USER_SPECS: Final[tuple[_UserSpec, ...]] = (
    _UserSpec(email="zhangmin@example-retail.local", name="张敏", role=Role.OWNER),
    _UserSpec(email="zhaolei@example-retail.local", name="赵磊", role=Role.ADMIN),
    _UserSpec(email="sunhao@example-retail.local", name="孙浩", role=Role.QA),
)


@dataclass(frozen=True)
class _CaseSpec:
    suite: str
    name: str
    source: CaseSource
    priority: Priority
    status: CaseStatus
    target_kind: TargetKind
    mcp_provider: str
    step_count: int  # 3..5


def _mcp_for(target: TargetKind) -> str:
    """# 把步骤的 TargetKind 映射到 MCP 服务商名（与 Task 9 规格一致）。"""
    if target == TargetKind.FE_WEB:
        return "playwright-mcp"
    if target == TargetKind.BE_REST:
        return "api-mcp"
    if target == TargetKind.DATA:
        return "postgres-mcp"
    if target == TargetKind.BE_GRAPHQL:
        return "graphql-mcp"
    return "playwright-mcp"


# 18 条用例：10 条 MANUAL、4 条 IMPORT、2 条 RECORDER、2 条 HEURISTIC_CRAWL。
# 1-2 条 DRAFT（其余 ACTIVE），优先级横跨 P0..P3，步骤数 3-5。
_CASE_SPECS: Final[tuple[_CaseSpec, ...]] = (
    # --- 认证测试集（5 条）---
    _CaseSpec(
        "Auth",
        "使用正确密码登录",
        CaseSource.MANUAL,
        Priority.P0,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        4,
    ),
    _CaseSpec(
        "Auth",
        "使用错误密码登录",
        CaseSource.MANUAL,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        3,
    ),
    _CaseSpec(
        "Auth",
        "Google OAuth 登录",
        CaseSource.RECORDER,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        5,
    ),
    _CaseSpec(
        "Auth",
        "密码重置流程",
        CaseSource.MANUAL,
        Priority.P2,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        4,
    ),
    _CaseSpec(
        "Auth",
        "令牌刷新接口",
        CaseSource.IMPORT,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.BE_REST,
        "api-mcp",
        3,
    ),
    # --- 结算测试集（5 条）---
    _CaseSpec(
        "Checkout",
        "加入购物车",
        CaseSource.MANUAL,
        Priority.P0,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        4,
    ),
    _CaseSpec(
        "Checkout",
        "使用优惠券",
        CaseSource.MANUAL,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        5,
    ),
    _CaseSpec(
        "Checkout",
        "信用卡完成支付",
        CaseSource.MANUAL,
        Priority.P0,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        5,
    ),
    _CaseSpec(
        "Checkout",
        "订单确认接口",
        CaseSource.IMPORT,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.BE_REST,
        "api-mcp",
        3,
    ),
    _CaseSpec(
        "Checkout",
        "税费计算边界场景",
        CaseSource.HEURISTIC_CRAWL,
        Priority.P2,
        CaseStatus.DRAFT,
        TargetKind.BE_REST,
        "api-mcp",
        4,
    ),
    # --- 商品目录测试集（4 条）---
    _CaseSpec(
        "Catalog",
        "按关键词搜索商品",
        CaseSource.MANUAL,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        3,
    ),
    _CaseSpec(
        "Catalog",
        "按分类筛选",
        CaseSource.MANUAL,
        Priority.P2,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        3,
    ),
    _CaseSpec(
        "Catalog",
        "商品详情页渲染",
        CaseSource.RECORDER,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        4,
    ),
    _CaseSpec(
        "Catalog",
        "库存接口查询",
        CaseSource.IMPORT,
        Priority.P2,
        CaseStatus.ACTIVE,
        TargetKind.BE_REST,
        "api-mcp",
        3,
    ),
    # --- 管理测试集（4 条）---
    _CaseSpec(
        "Admin",
        "CSV 批量导入商品",
        CaseSource.MANUAL,
        Priority.P2,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        5,
    ),
    _CaseSpec(
        "Admin",
        "管理用户角色",
        CaseSource.MANUAL,
        Priority.P1,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        4,
    ),
    _CaseSpec(
        "Admin",
        "审计日志导出",
        CaseSource.IMPORT,
        Priority.P3,
        CaseStatus.DRAFT,
        TargetKind.BE_REST,
        "api-mcp",
        3,
    ),
    _CaseSpec(
        "Admin",
        "仪表盘小组件热力图",
        CaseSource.HEURISTIC_CRAWL,
        Priority.P3,
        CaseStatus.ACTIVE,
        TargetKind.FE_WEB,
        "playwright-mcp",
        3,
    ),
)


@dataclass(frozen=True)
class _RunSpec:
    name: str
    branch: str
    status: RunStatus
    fail_step_index: int | None  # None=全部通过，否则在该（0 起）下标处 FAIL/ERROR
    error_run: bool  # 为 True 时，失败步骤记为 ERROR 而不是 FAIL


_RUN_SPECS: Final[tuple[_RunSpec, ...]] = (
    _RunSpec("CI #2041 main", "main", RunStatus.PASS, None, False),
    _RunSpec("CI #2042 main", "main", RunStatus.PASS, None, False),
    _RunSpec("CI #2043 release-1.4", "release-1.4", RunStatus.FAIL, 2, False),
    _RunSpec("CI #2044 release-1.4", "release-1.4", RunStatus.FAIL, 1, False),
    _RunSpec("CI #2045 main", "main", RunStatus.ERROR, 0, True),
)


@dataclass(frozen=True)
class _IntegrationSpec:
    kind: IntegrationKind
    name: str
    status: str  # 「active」或「disconnected」
    secret: str | None  # 明文 PAT/token（写入时加密）；未连接时为 None


_INTEGRATION_SPECS: Final[tuple[_IntegrationSpec, ...]] = (
    _IntegrationSpec(
        IntegrationKind.GITHUB, "GitHub（example-retail）", "active", "ghp_seed_pat_001"
    ),
    _IntegrationSpec(
        IntegrationKind.JIRA, "Jira (示例零售)", "active", "jira-token-seed-001"
    ),
    _IntegrationSpec(IntegrationKind.SLACK, "Slack（#qa-alerts）", "disconnected", None),
    _IntegrationSpec(IntegrationKind.LINEAR, "Linear（产品）", "disconnected", None),
    _IntegrationSpec(IntegrationKind.JENKINS, "Jenkins（内部 CI）", "disconnected", None),
    _IntegrationSpec(
        IntegrationKind.MCP_BROWSER_USE, "Browser-Use MCP（预发布）", "disconnected", None
    ),
    _IntegrationSpec(
        IntegrationKind.MCP_PLAYWRIGHT, "Playwright MCP（内置）", "active", "mcp-playwright-key"
    ),
    _IntegrationSpec(IntegrationKind.MCP_API, "API MCP（内置）", "active", "mcp-api-key"),
    _IntegrationSpec(IntegrationKind.MCP_POSTGRES, "Postgres MCP（预发布）", "disconnected", None),
)


@dataclass(frozen=True)
class _DefectSpec:
    title: str
    severity: Severity
    status: DefectStatus
    case_name: str  # 匹配 _CaseSpec.name
    run_name: str  # 匹配 _RunSpec.name
    component: str
    description: str


_DEFECT_SPECS: Final[tuple[_DefectSpec, ...]] = (
    _DefectSpec(
        title="结算支付在取整金额时返回 500",
        severity=Severity.CRITICAL,
        status=DefectStatus.OPEN,
        case_name="信用卡完成支付",
        run_name="CI #2043 release-1.4",
        component="checkout",
        description="税额取整破坏了支付渠道调用。",
    ),
    _DefectSpec(
        title="优惠券折扣偶尔被重复应用",
        severity=Severity.HIGH,
        status=DefectStatus.IN_PROGRESS,
        case_name="使用优惠券",
        run_name="CI #2044 release-1.4",
        component="checkout",
        description="购物车与支付之间的幂等键不一致。",
    ),
    _DefectSpec(
        title="弱网下登录按钮闪烁",
        severity=Severity.MEDIUM,
        status=DefectStatus.RESOLVED,
        case_name="使用正确密码登录",
        run_name="CI #2045 main",
        component="auth",
        description="react-hydrate 与功能开关拉取之间的 CSS 竞态。",
    ),
)


@dataclass(frozen=True)
class _RequirementSpec:
    title: str
    description: str
    linked_cases: tuple[str, ...]  # _CASE_SPECS.name 的子集；为空 → 未关联阻塞项


_REQUIREMENT_SPECS: Final[tuple[_RequirementSpec, ...]] = (
    _RequirementSpec(
        title="用户可用邮箱 + 密码登录",
        description="所有客户角色都可使用的主登录流程。",
        linked_cases=("使用正确密码登录", "使用错误密码登录"),
    ),
    _RequirementSpec(
        title="用户可完成付费结算",
        description="购物车 → 支付 → 确认的正常路径。",
        linked_cases=(
            "加入购物车",
            "信用卡完成支付",
            "订单确认接口",
        ),
    ),
    _RequirementSpec(
        title="商品搜索返回相关商品",
        description="搜索服务优先排序在售 SKU。",
        linked_cases=("按关键词搜索商品", "按分类筛选"),
    ),
    _RequirementSpec(
        title="管理员可管理用户角色",
        description="面向 OWNER/ADMIN/QA/VIEWER 的 RBAC 管理。",
        linked_cases=("管理用户角色",),
    ),
    _RequirementSpec(
        title="管理员可审计数据导出",
        description="审计日志导出器写出已签名 CSV。",
        linked_cases=("审计日志导出",),
    ),
    # 有意不关联 → 就绪阻塞项 fixture。
    _RequirementSpec(
        title="移动端商品浏览对齐",
        description="v1 不做 —— 用于就绪度阻塞测试的跟踪项。",
        linked_cases=(),
    ),
)


_MCP_PROVIDERS: Final[tuple[tuple[str, str, str, TargetKind], ...]] = (
    ("playwright-mcp", "playwright", "stdio://playwright", TargetKind.FE_WEB),
    ("api-mcp", "api", "stdio://api-http", TargetKind.BE_REST),
)


# 确定性用户 UUID，使重复执行收敛（在固定命名空间上取 UUID5）。
_USER_NS: Final = uuid.UUID("00000000-0000-0000-0000-00000000aaaa")


def _user_uuid(email: str) -> uuid.UUID:
    return uuid.uuid5(_USER_NS, email)


_PROMPT_NAME: Final = "v1/generate-from-prd"
_PROMPT_VERSION: Final = "1.0.0"
_PROMPT_CONTENT: Final = (
    "You are Divine's PRD-to-test-case generator. "
    "Given a product requirements document, produce one TestCase JSON per acceptance criterion."
)


def _prompt_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# --- 播种器 ------------------------------------------------------------------


class Seeder:
    """幂等的示例零售播种器，封装一个 ``AsyncSession``。

    所有 ``ensure_*`` 方法都可重复调用 —— 它们在插入前按稳定的
    自然键（slug、email、``(workspace_id, name)``…）查行。会话由调用方
    自行提交（CLI 入口会做）。

    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._password_helper = PasswordHelper()
        # ensure_* 方法填充的缓存，好让后续步骤无需重新查询
        # 就能回引。惰性填充。
        self._workspace: Workspace | None = None
        self._users: dict[str, User] = {}
        self._project: Project | None = None
        self._suites: dict[str, Suite] = {}
        self._cases: dict[str, TestCase] = {}
        self._runs: dict[str, Run] = {}

    # --- 工作区 / 用户 / 成员关系 --------------------------------------------

    async def ensure_workspace(self) -> Workspace:
        row = await self.session.scalar(select(Workspace).where(Workspace.slug == WORKSPACE_SLUG))
        if row is None:
            row = Workspace(slug=WORKSPACE_SLUG, name=WORKSPACE_NAME)
            self.session.add(row)
            await self.session.flush()
        self._workspace = row
        return row

    async def ensure_users(self) -> dict[str, User]:
        """插入张敏 / 赵磊 / 孙浩（按 email 幂等）。

        密码经 FastAPI-Users 的 ``PasswordHelper`` 哈希，因此开发登录
        流程对每个播种用户都接受 ``DEV_PASSWORD``。

        """
        hashed = self._password_helper.hash(DEV_PASSWORD)
        # ``User.email`` 在 ``TYPE_CHECKING`` 下被 FastAPI-Users 基类声明为
        # 普通 ``str``（运行时是真实的 Mapped 列），所以 mypy 需要走
        # 表列访问路径才能识别 ``==`` 重载。
        email_col = User.__table__.c.email
        for spec in _USER_SPECS:
            row = await self.session.scalar(select(User).where(email_col == spec.email))
            if row is None:
                row = User(
                    id=_user_uuid(spec.email),
                    email=spec.email,
                    hashed_password=hashed,
                    is_active=True,
                    is_superuser=False,
                    is_verified=True,
                    name=spec.name,
                )
                self.session.add(row)
                await self.session.flush()
            self._users[spec.email] = row
        return self._users

    async def ensure_memberships(self) -> None:
        ws = self._require_workspace()
        for spec in _USER_SPECS:
            user = self._users[spec.email]
            existing = await self.session.scalar(
                select(Membership).where(
                    Membership.workspace_id == ws.id,
                    Membership.user_id == user.id,
                )
            )
            if existing is None:
                self.session.add(Membership(workspace_id=ws.id, user_id=user.id, role=spec.role))
        await self.session.flush()

    # --- 项目 / 测试集 --------------------------------------------------------

    async def ensure_project(self) -> Project:
        ws = self._require_workspace()
        row = await self.session.scalar(
            select(Project).where(Project.workspace_id == ws.id, Project.slug == PROJECT_SLUG)
        )
        if row is None:
            row = Project(workspace_id=ws.id, slug=PROJECT_SLUG, name=PROJECT_NAME)
            self.session.add(row)
            await self.session.flush()
        self._project = row
        return row

    async def ensure_suites(self) -> dict[str, Suite]:
        project = self._require_project()
        for name, order in _SUITE_SPECS:
            existing = await self.session.scalar(
                select(Suite).where(Suite.project_id == project.id, Suite.name == name)
            )
            if existing is None:
                existing = Suite(project_id=project.id, name=name, order=order)
                self.session.add(existing)
                await self.session.flush()
            self._suites[name] = existing
        return self._suites

    # --- 测试用例 --------------------------------------------------------------

    async def ensure_test_cases(self) -> dict[str, TestCase]:
        ws = self._require_workspace()
        case_repo = TestCaseRepo(self.session)
        for spec in _CASE_SPECS:
            suite = self._suites[spec.suite]
            existing = await self.session.scalar(
                select(TestCase).where(TestCase.suite_id == suite.id, TestCase.name == spec.name)
            )
            if existing is None:
                existing = await case_repo.create(
                    TestCaseCreate(
                        suite_id=suite.id,
                        name=spec.name,
                        source=spec.source,
                        status=spec.status,
                        priority=spec.priority,
                    ),
                    workspace_id=ws.id,
                )
                # 步骤 + 一个与测试集匹配的标签。
                for order_idx in range(spec.step_count):
                    step = TestStep(
                        case_id=existing.id,
                        order=order_idx,
                        action=f"{spec.name} 的第 {order_idx + 1} 步",
                        expected=f"观察到第 {order_idx + 1} 步结果",
                        code=(
                            f"// {spec.mcp_provider} step {order_idx + 1}\n"
                            f"await mcp.call('act', {{ id: '{order_idx + 1}' }});"
                        ),
                        mcp_provider=spec.mcp_provider,
                        target_kind=spec.target_kind,
                    )
                    self.session.add(step)
                self.session.add(CaseTag(case_id=existing.id, tag=spec.suite.lower()))
                await self.session.flush()
            self._cases[spec.name] = existing
        return self._cases

    # --- 执行 / 步骤 / 产物 ----------------------------------------------------

    async def ensure_runs(self) -> dict[str, Run]:
        """插入 5 次执行，含每步结果 + 失败项上的产物。

        每次执行关联的用例集合是确定性的 —— 前 5 条用例（跨所有
        测试集）为各执行的步骤列表播种，于是失败落在有意义的
        目标上，测试报告器也能一致地查到 `case_public_id` /
        `run_public_id`。

        """
        ws = self._require_workspace()
        project = self._require_project()
        run_repo = RunRepo(self.session)

        # 为执行步骤生成挑一个确定性的有序用例切片。
        case_pool: list[TestCase] = [self._cases[s.name] for s in _CASE_SPECS]

        for spec in _RUN_SPECS:
            existing = await self.session.scalar(
                select(Run).where(Run.project_id == project.id, Run.name == spec.name)
            )
            if existing is None:
                existing = await run_repo.create(
                    RunCreate(
                        project_id=project.id,
                        name=spec.name,
                        trigger=RunTrigger.CI_PUSH,
                        branch=spec.branch,
                        status=spec.status,
                    ),
                    workspace_id=ws.id,
                )
                # 每次执行 5 步，对应 pool[:5] 中的每条用例。
                pass_count = 0
                fail_count = 0
                for step_order, case in enumerate(case_pool[:5]):
                    if spec.fail_step_index is not None and step_order == spec.fail_step_index:
                        outcome = StepOutcome.ERROR if spec.error_run else StepOutcome.FAIL
                    else:
                        outcome = StepOutcome.PASS
                    rs = RunStep(
                        run_id=existing.id,
                        case_id=case.id,
                        step_order=step_order,
                        outcome=outcome,
                        stdout=None,
                        stderr=(
                            f"step {step_order} {outcome.value}"
                            if outcome != StepOutcome.PASS
                            else None
                        ),
                        error_message=(
                            f"{outcome.value}: assertion failed at step {step_order}"
                            if outcome != StepOutcome.PASS
                            else None
                        ),
                    )
                    self.session.add(rs)
                    await self.session.flush()
                    if outcome == StepOutcome.PASS:
                        pass_count += 1
                    else:
                        fail_count += 1
                        # 每个失败步骤一张截图产物。
                        self.session.add(
                            Artifact(
                                run_step_id=rs.id,
                                kind=ArtifactKind.SCREENSHOT,
                                url=(
                                    f"s3://divine-artifacts/seed/"
                                    f"{existing.public_id}/step-{step_order}.png"
                                ),
                                size_bytes=128_000,
                                mime_type="image/png",
                            )
                        )
                existing.total_steps = pass_count + fail_count
                existing.passed_steps = pass_count
                existing.failed_steps = fail_count
                await self.session.flush()
            self._runs[spec.name] = existing
        return self._runs

    # --- 缺陷 ------------------------------------------------------------------

    async def ensure_defects(self) -> list[Defect]:
        ws = self._require_workspace()
        defect_repo = DefectRepo(self.session)
        out: list[Defect] = []
        for spec in _DEFECT_SPECS:
            existing = await self.session.scalar(
                select(Defect).where(Defect.workspace_id == ws.id, Defect.title == spec.title)
            )
            if existing is None:
                case = self._cases[spec.case_name]
                run = self._runs[spec.run_name]
                existing = await defect_repo.create(
                    DefectCreate(
                        workspace_id=ws.id,
                        title=spec.title,
                        severity=spec.severity,
                        status=spec.status,
                        component=spec.component,
                        created_by="seed-script",
                        test_case_id=case.id,
                        run_id=run.id,
                        agent_diagnosis_kind=DiagnosisKind.MANUAL_TRIAGE,
                        description=spec.description,
                    )
                )
            out.append(existing)
        return out

    # --- 需求 + 关联 ----------------------------------------------------------

    async def ensure_requirements(self) -> list[Requirement]:
        ws = self._require_workspace()
        project = self._require_project()
        req_repo = RequirementRepo(self.session)
        out: list[Requirement] = []
        for spec in _REQUIREMENT_SPECS:
            existing = await self.session.scalar(
                select(Requirement).where(
                    Requirement.project_id == project.id, Requirement.title == spec.title
                )
            )
            if existing is None:
                existing = await req_repo.create(
                    RequirementCreate(
                        project_id=project.id,
                        title=spec.title,
                        description=spec.description,
                    ),
                    workspace_id=ws.id,
                )
                for case_name in spec.linked_cases:
                    case = self._cases[case_name]
                    self.session.add(RequirementLink(requirement_id=existing.id, case_id=case.id))
                await self.session.flush()
            out.append(existing)
        return out

    # --- 集成 ------------------------------------------------------------------

    async def ensure_integrations(self) -> list[Integration]:
        ws = self._require_workspace()
        out: list[Integration] = []
        for spec in _INTEGRATION_SPECS:
            existing = await self.session.scalar(
                select(Integration).where(
                    Integration.workspace_id == ws.id,
                    Integration.kind == spec.kind,
                    Integration.name == spec.name,
                )
            )
            if existing is None:
                existing = Integration(
                    workspace_id=ws.id,
                    kind=spec.kind,
                    name=spec.name,
                    config={"seeded": True},
                    secrets_encrypted=spec.secret,  # EncryptedBytes 在绑定时加密
                    status=spec.status,
                )
                self.session.add(existing)
                await self.session.flush()
            out.append(existing)
        return out

    # --- MCP 服务商 ------------------------------------------------------------

    async def ensure_mcp_providers(self) -> list[McpProvider]:
        ws = self._require_workspace()
        out: list[McpProvider] = []
        for name, kind, endpoint, default_target in _MCP_PROVIDERS:
            existing = await self.session.scalar(
                select(McpProvider).where(
                    McpProvider.workspace_id == ws.id, McpProvider.name == name
                )
            )
            if existing is None:
                existing = McpProvider(
                    workspace_id=ws.id,
                    name=name,
                    kind=kind,
                    endpoint=endpoint,
                    transport=McpTransport.STDIO,
                    config_json={},
                    is_default_for_target={default_target.value: True},
                    health_status="unknown",
                )
                self.session.add(existing)
                await self.session.flush()
            out.append(existing)
        return out

    # --- LLM 配置 / 能力 / 提示词 ----------------------------------------------

    async def ensure_llm_config(self) -> LLMConfig:
        ws = self._require_workspace()
        existing = await self.session.scalar(
            select(LLMConfig).where(LLMConfig.workspace_id == ws.id)
        )
        if existing is None:
            existing = LLMConfig(
                workspace_id=ws.id,
                provider="none",
                model="none",
                config_json={},
                is_active=False,
            )
            self.session.add(existing)
            await self.session.flush()
        return existing

    async def ensure_workspace_capability(self) -> WorkspaceCapability:
        ws = self._require_workspace()
        existing = await self.session.scalar(
            select(WorkspaceCapability).where(WorkspaceCapability.workspace_id == ws.id)
        )
        if existing is None:
            existing = WorkspaceCapability(
                workspace_id=ws.id,
                autonomy_level=AutonomyLevel.MANUAL,
                features_json={},
            )
            self.session.add(existing)
            await self.session.flush()
        return existing

    async def ensure_prompt_version(self) -> PromptVersion:
        existing = await self.session.scalar(
            select(PromptVersion).where(
                PromptVersion.name == _PROMPT_NAME, PromptVersion.version == _PROMPT_VERSION
            )
        )
        if existing is None:
            existing = PromptVersion(
                name=_PROMPT_NAME,
                version=_PROMPT_VERSION,
                content=_PROMPT_CONTENT,
                hash=_prompt_hash(_PROMPT_CONTENT),
            )
            self.session.add(existing)
            await self.session.flush()
        return existing

    # --- 编排 ------------------------------------------------------------------

    async def run_all(self) -> None:
        """按依赖顺序执行每个 ``ensure_*`` 步骤。"""
        await self.ensure_workspace()
        await self.ensure_users()
        await self.ensure_memberships()
        await self.ensure_project()
        await self.ensure_suites()
        await self.ensure_test_cases()
        await self.ensure_runs()
        await self.ensure_defects()
        await self.ensure_requirements()
        await self.ensure_integrations()
        await self.ensure_mcp_providers()
        await self.ensure_llm_config()
        await self.ensure_workspace_capability()
        await self.ensure_prompt_version()

    # --- 内部实现 --------------------------------------------------------------

    def _require_workspace(self) -> Workspace:
        if self._workspace is None:
            raise RuntimeError("ensure_workspace() must run before this step")
        return self._workspace

    def _require_project(self) -> Project:
        if self._project is None:
            raise RuntimeError("ensure_project() must run before this step")
        return self._project


# --- CLI --------------------------------------------------------------------


async def _amain() -> None:
    async with (
        lifespan_engine() as (_, session_factory),
        session_factory() as session,
    ):
        seeder = Seeder(session)
        await seeder.run_all()
        await session.commit()


def main() -> None:
    """CLI 入口 —— ``python -m divine_db.seed``。

    经 :class:`DbSettings` 读取 ``DIVINE_DATABASE_URL``，打开一个异步
    会话，运行播种器并提交。幂等 —— 可安全重复执行。

    """
    asyncio.run(_amain())


__all__: Sequence[str] = ("DEV_PASSWORD", "Seeder", "main")


if __name__ == "__main__":  # pragma: no cover - exercised via the module CLI
    main()
