"""入站 CI / git 服务商 / 缺陷跟踪器 webhook 接收器的共享工具。

实现被 M1d-16（GitHub）、M1d-17（GitLab）与 M1d-18（Jira）复用的原语：

1. **按集成密钥解析工作区** —— :class:`Integration` 行携带匹配的
   加密密钥的那个工作区，就是代其入队执行的租户。
   对每个候选都做常量时间比较，使错误密钥的响应
   无法被计时。随附两个变体：
   - :func:`resolve_workspace_by_token` 用于请求头令牌型服务商（GitLab）。
   - :func:`resolve_workspace_by_secret` 用于 URL 密钥型服务商（Jira），
     它还会检查 ``Integration.config['webhook_secret']``。

2. **GitHub HMAC 校验** —— :func:`verify_github_hmac` 解析出这样一条集成行：
   其密钥对原始 body 做 HMAC-SHA256 后等于传入的
   ``X-Hub-Signature-256`` 头。对每个候选都做常量时间比较。

3. **经 Redis SETNX 做执行去重** —— 以 ``project_id`` + ``commit_sha`` +
   ``trigger``（CI/git 服务商）或 ``workspace_id`` + ``issue_key`` +
   ``changelog_id``（Jira）为键。按 plan-05b，TTL 默认 60 s。首次调用
   辅助函数返回 ``True``，去重命中返回 ``False``；接收器在去重命中时
   短路为 200 ``ignored`` 响应。

4. **门禁套件选择解析** —— 返回项目固定的 ``gating_suite_id``
   （优先），或回退到所有打了 ``smoke`` 标签的活跃用例。
   两者都未配置时返回 ``None``（Q4 默认 → 200 ignored）。

这里不 import HTTP / FastAPI，使接收器服务无需请求作用域即可
单测，也便于将来的 webhook 处理器（Jenkins……）复用。
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from divine_db.models.case import CaseTag, TestCase
from divine_db.models.integration import Integration
from divine_db.models.project import Project, Suite
from divine_shared.domain.enums import IntegrationKind

if TYPE_CHECKING:
    from collections.abc import Sequence


# GitHub 签名头前缀。导出为常量，使路由可以对一个
# 前缀错误的头（例如有人发了旧的 ``sha1=`` 变体）分支，
# 而无需重新硬编码字面量。
GITHUB_SIGNATURE_PREFIX = "sha256="


# Smoke 回退标签——项目未固定 ``gating_suite_id`` 时，
# 携带该标签的用例会被自动选中。
SMOKE_TAG = "smoke"


# 去重 TTL——plan-05b 定为 60 秒。暴露为常量，使 GitHub
# 接收器（M1d-16）可在未来的规格变更要求时按 push 与 PR 分别覆盖。
DEFAULT_DEDUP_TTL_SECONDS = 60


# ---------------------------------------------------------------------------
# Redis 去重
# ---------------------------------------------------------------------------


class _RedisLike(Protocol):
    """去重辅助函数所用的 ``redis.asyncio.Redis`` 子集。

        声明为 Protocol，使测试可以传入 ``fakeredis.aioredis.FakeRedis``
        （或内联桩）而不必继承 SDK。签名对应
        ``redis-py`` 的 ``set(name, value, *, nx, ex)``。
    """

    async def set(
        self,
        name: str,
        value: object,
        *,
        nx: bool = False,
        ex: int | None = None,
    ) -> object: ...


async def setnx_dedup(
    redis: _RedisLike,
    *,
    project_id: str,
    commit_sha: str,
    trigger: str,
    ttl_seconds: int = DEFAULT_DEDUP_TTL_SECONDS,
) -> bool:
    """TTL 内首次调用返回 ``True``，去重命中返回 ``False``。

        键形 ``dedup:run:{project_id}:{commit_sha}:{trigger}`` 正是
        plan-05b §M1d-16 写明的；GitHub 接收器共享同一键
        空间，因此同一提交 + 项目的一次 GitHub push 与一次 GitLab push
        （``trigger`` 值不同：``WEBHOOK_GITHUB`` 与 ``WEBHOOK_GITLAB``）不会
        相撞——两次执行都会被入队。

        在省略 ``commit_sha`` 的载荷上（无提交的 tag push、
        没有 last_commit 的 MR ``update``）它可能是空字符串。我们仍
        以它为去重键，因为 60 s 内两个 sha 为空的载荷
        从 CI 视角仍代表同一个「空操作」事件，
        我们不想入队两次。
    """
    key = f"dedup:run:{project_id}:{commit_sha}:{trigger}"
    result = await redis.set(name=key, value="1", nx=True, ex=ttl_seconds)
    return bool(result)


async def setnx_jira_dedup(
    redis: _RedisLike,
    *,
    workspace_id: str,
    issue_key: str,
    changelog_id: str,
    ttl_seconds: int = DEFAULT_DEDUP_TTL_SECONDS,
) -> bool:
    """TTL 内首次调用返回 ``True``，去重命中返回 ``False``（Jira）。

        键形 ``dedup:jira:webhook:{workspace_id}:{issue_key}:{changelog_id}``
        正是 plan-05b §M1d-18 写明的。Jira 省略 changelog 块时
        ``changelog_id`` 可能是空字符串。
    """
    key = f"dedup:jira:webhook:{workspace_id}:{issue_key}:{changelog_id}"
    result = await redis.set(name=key, value="1", nx=True, ex=ttl_seconds)
    return bool(result)


# ---------------------------------------------------------------------------
# 工作区 + 项目解析
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WebhookTenant:
    """针对单个 webhook 认证通过的工作区 + 集成对。

        暴露 ``integration``，使调用方可以把集成 id 存到
        审计行的 ``metadata`` 上，便于重放排障。
    """

    workspace_id: str
    integration: Integration


async def resolve_workspace_by_token(
    session: AsyncSession, *, kind: IntegrationKind, token: str
) -> WebhookTenant | None:
    """返回密钥与 ``token`` 匹配的工作区 + 集成（GitLab 风格请求头）。

        遍历给定 ``kind`` 的每条 ``Integration`` 行，对解密后的密钥
        做常量时间比较。
        :class:`~divine_core.crypto.EncryptedBytes` 列在读取属性时透明解密，
        因此一次 ``select`` 足够——我们不在这里暴露任何
        原始密文操作。

        无集成匹配时返回 ``None``；调用方把它转成
        ``401 Unauthorized``。无论是否已找到匹配，常量时间循环都会
        跑完，使响应计时不携带任何「哪个（若有）集成匹配」的信息。
    """
    stmt = select(Integration).where(Integration.kind == kind)
    rows: Sequence[Integration] = (await session.scalars(stmt)).all()
    matched: WebhookTenant | None = None
    token_bytes = token.encode("utf-8")
    for row in rows:
        secret_plain = row.secrets_encrypted
        if secret_plain is None:
            hmac.compare_digest(token_bytes, token_bytes)
            continue
        secret_bytes = secret_plain.encode("utf-8")
        if hmac.compare_digest(secret_bytes, token_bytes) and matched is None:
            matched = WebhookTenant(workspace_id=row.workspace_id, integration=row)
    return matched


async def resolve_workspace_by_secret(
    session: AsyncSession, *, kind: IntegrationKind, secret: str
) -> WebhookTenant | None:
    """返回 webhook 密钥与 ``secret`` 匹配的工作区 + 集成。

        按每条集成行的解析顺序：

        1. ``Integration.config['webhook_secret']`` 若存在（Jira URL 内嵌
           密钥的文档化 v1 位置——Jira webhook 没有
           HMAC 头）。
        2. ``Integration.secrets_encrypted`` 作为向后兼容接缝，
           供把认证凭证复用为 webhook 密钥的集成使用。

        对每个候选运行 :func:`hmac.compare_digest`，使响应
        计时不携带任何「哪个（若有）集成匹配」的信息。
        首个匹配即胜，但循环继续，使错误密钥的调用耗费
        与正确密钥相同的墙钟时间。

        无集成匹配时返回 ``None``；调用方把它转成
        ``401 Unauthorized``。
    """
    stmt = select(Integration).where(Integration.kind == kind)
    rows: Sequence[Integration] = (await session.scalars(stmt)).all()
    matched: WebhookTenant | None = None
    secret_bytes = secret.encode("utf-8")
    for row in rows:
        candidate = _resolve_webhook_secret(row)
        if candidate is None:
            hmac.compare_digest(secret_bytes, secret_bytes)
            continue
        candidate_bytes = candidate.encode("utf-8")
        if (
            len(candidate_bytes) == len(secret_bytes)
            and hmac.compare_digest(candidate_bytes, secret_bytes)
            and matched is None
        ):
            matched = WebhookTenant(workspace_id=row.workspace_id, integration=row)
    return matched


def _resolve_webhook_secret(row: Integration) -> str | None:
    """从 config / secrets 中取出按集成的 webhook 密钥，没有则 ``None``。

        存在时 config 优先，使未来某个独立于 API 凭证轮换
        webhook 密钥的前端流程不会渗入认证
        界面。
    """
    cfg = row.config or {}
    if isinstance(cfg, dict):
        candidate = cfg.get("webhook_secret")
        if isinstance(candidate, str) and candidate:
            return candidate
    secret = row.secrets_encrypted
    if isinstance(secret, str) and secret:
        return secret
    return None


async def verify_github_hmac(
    session: AsyncSession, *, body: bytes, signature_header: str
) -> WebhookTenant | None:
    """返回其密钥对 ``body`` 做 HMAC 签名后等于 ``signature_header`` 的 GitHub 租户。"""
    if not signature_header.startswith(GITHUB_SIGNATURE_PREFIX):
        hmac.new(b"\x00", body, hashlib.sha256).hexdigest()
        return None
    supplied_hex = signature_header[len(GITHUB_SIGNATURE_PREFIX) :]
    supplied_bytes = supplied_hex.encode("ascii")
    stmt = select(Integration).where(Integration.kind == IntegrationKind.GITHUB)
    rows: Sequence[Integration] = (await session.scalars(stmt)).all()
    matched: WebhookTenant | None = None
    for row in rows:
        secret_plain = row.secrets_encrypted
        if secret_plain is None:
            hmac.new(b"\x00", body, hashlib.sha256).hexdigest()
            hmac.compare_digest(supplied_bytes, supplied_bytes)
            continue
        secret_bytes = secret_plain.encode("utf-8")
        expected_hex = hmac.new(secret_bytes, body, hashlib.sha256).hexdigest()
        expected_bytes = expected_hex.encode("ascii")
        if hmac.compare_digest(expected_bytes, supplied_bytes) and matched is None:
            matched = WebhookTenant(workspace_id=row.workspace_id, integration=row)
    return matched


async def resolve_github_project(
    session: AsyncSession,
    *,
    tenant: WebhookTenant,
    repo_full_name: str | None,
) -> Project | None:
    """为入站 GitHub 事件解析本地 :class:`Project`。"""
    cfg = tenant.integration.config or {}
    if not isinstance(cfg, dict):
        return None
    local_id = cfg.get("local_project_id")
    if not isinstance(local_id, str):
        return None
    expected_repo = cfg.get("github_repo")
    if (
        isinstance(expected_repo, str)
        and expected_repo
        and (repo_full_name is None or expected_repo != repo_full_name)
    ):
        return None
    project = await session.get(Project, local_id)
    if project is None or project.workspace_id != tenant.workspace_id:
        return None
    return project


async def resolve_project_from_payload(
    session: AsyncSession,
    *,
    tenant: WebhookTenant,
    external_project_id: int | None,
    external_path: str | None,
) -> Project | None:
    """查找入站载荷（GitLab）所引用的本地 :class:`Project`。"""
    del external_project_id, external_path  # 供未来的 M2 查找消费
    cfg = tenant.integration.config or {}
    local_id = cfg.get("local_project_id") if isinstance(cfg, dict) else None
    if not isinstance(local_id, str):
        return None
    project = await session.get(Project, local_id)
    if project is None or project.workspace_id != tenant.workspace_id:
        return None
    return project


# ---------------------------------------------------------------------------
# 门禁套件选择
# ---------------------------------------------------------------------------


async def resolve_gating_selection(
    session: AsyncSession, *, project: Project
) -> list[dict[str, object]] | None:
    """返回门禁执行所需的 ``selection`` 载荷，或 ``None``。"""
    case_ids: list[str] = []
    if project.gating_suite_id is not None:
        suite = await session.get(Suite, project.gating_suite_id)
        if suite is not None and suite.deleted_at is None:
            stmt_suite = (
                select(TestCase.id)
                .where(
                    TestCase.suite_id == project.gating_suite_id,
                    TestCase.deleted_at.is_(None),
                )
                .order_by(TestCase.order_in_suite.asc(), TestCase.created_at.asc())
            )
            case_ids = list((await session.scalars(stmt_suite)).all())
    if not case_ids:
        stmt_smoke = (
            select(TestCase.id)
            .join(Suite, Suite.id == TestCase.suite_id)
            .where(
                Suite.project_id == project.id,
                Suite.deleted_at.is_(None),
                TestCase.deleted_at.is_(None),
                TestCase.id.in_(select(CaseTag.case_id).where(CaseTag.tag == SMOKE_TAG)),
            )
            .order_by(TestCase.created_at.asc())
        )
        case_ids = list((await session.scalars(stmt_smoke)).all())
    if not case_ids:
        return None
    return [{"case_id": cid} for cid in case_ids]
