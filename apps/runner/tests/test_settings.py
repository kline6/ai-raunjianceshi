""":class:`divine_runner.settings.RunnerSettings` 的测试。

断言：
* 默认值稳定，省略环境变量也能得到已知配置；
* 带前缀的环境变量（``DIVINE_RUNNER_*``）覆盖默认值；
* 数据库 URL 回退到共享的 ``DIVINE_DATABASE_URL``，于是与
  ``apps/api`` 一起部署时 worker 不需要自己再配一份；
* MCP 工作区上限认无前缀的
  ``DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE``，于是 :mod:`divine_mcp.pool` 与
  worker 看到同一个值。
"""

from __future__ import annotations

import pytest
from divine_runner.settings import RunnerSettings, get_settings


@pytest.mark.usefixtures("clean_runner_env")
def test_defaults_when_no_env() -> None:
    """没有环境变量 → 采用文档化的默认值。"""
    settings = RunnerSettings()
    assert settings.redis_url == "redis://localhost:6379/0"
    assert settings.database_url.startswith("postgresql+asyncpg://")
    assert settings.max_jobs_concurrent == 4
    assert settings.max_retries == 2
    assert settings.job_timeout_seconds == 1800
    assert settings.mcp_max_sessions_per_workspace == 16
    assert settings.mcp_queue_timeout_seconds == 30.0
    assert settings.queue_name == "divine:runs"


@pytest.mark.usefixtures("clean_runner_env")
def test_prefixed_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """``DIVINE_RUNNER_*`` 环境变量覆盖默认值。"""
    monkeypatch.setenv("DIVINE_RUNNER_REDIS_URL", "redis://h:1/2")
    monkeypatch.setenv("DIVINE_RUNNER_MAX_JOBS_CONCURRENT", "8")
    monkeypatch.setenv("DIVINE_RUNNER_JOB_TIMEOUT_SECONDS", "600")
    monkeypatch.setenv("DIVINE_RUNNER_MAX_RETRIES", "5")
    monkeypatch.setenv("DIVINE_RUNNER_QUEUE_NAME", "divine:runs:custom")
    settings = RunnerSettings()
    assert settings.redis_url == "redis://h:1/2"
    assert settings.max_jobs_concurrent == 8
    assert settings.job_timeout_seconds == 600
    assert settings.max_retries == 5
    assert settings.queue_name == "divine:runs:custom"


@pytest.mark.usefixtures("clean_runner_env")
def test_concurrency_alias_overrides_max_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """``DIVINE_RUNNER_CONCURRENCY`` 是 max_jobs_concurrent 的规范别名。"""
    monkeypatch.setenv("DIVINE_RUNNER_CONCURRENCY", "12")
    assert RunnerSettings().max_jobs_concurrent == 12


@pytest.mark.usefixtures("clean_runner_env")
def test_database_url_falls_back_to_shared_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """只设了 ``DIVINE_DATABASE_URL`` 时 worker 也能取到它。"""
    shared = "postgresql+asyncpg://u:p@db:5432/divine"
    monkeypatch.setenv("DIVINE_DATABASE_URL", shared)
    assert RunnerSettings().database_url == shared


@pytest.mark.usefixtures("clean_runner_env")
def test_runner_prefixed_database_url_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    """``DIVINE_RUNNER_DATABASE_URL`` 覆盖共享默认值。"""
    monkeypatch.setenv("DIVINE_DATABASE_URL", "postgresql+asyncpg://shared/x")
    monkeypatch.setenv("DIVINE_RUNNER_DATABASE_URL", "postgresql+asyncpg://runner/y")
    assert RunnerSettings().database_url == "postgresql+asyncpg://runner/y"


@pytest.mark.usefixtures("clean_runner_env")
def test_mcp_workspace_cap_reads_shared_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """runner 读取 ``DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE``，从而与
    池自己的解析器保持一致（见 :mod:`divine_mcp.pool`）。"""
    monkeypatch.setenv("DIVINE_MCP_MAX_SESSIONS_PER_WORKSPACE", "32")
    assert RunnerSettings().mcp_max_sessions_per_workspace == 32


@pytest.mark.usefixtures("clean_runner_env")
def test_mcp_queue_timeout_reads_shared_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """``DIVINE_MCP_QUEUE_TIMEOUT_SECONDS``（无前缀）会流入 worker。"""
    monkeypatch.setenv("DIVINE_MCP_QUEUE_TIMEOUT_SECONDS", "5.5")
    assert RunnerSettings().mcp_queue_timeout_seconds == pytest.approx(5.5)


@pytest.mark.usefixtures("clean_runner_env")
def test_get_settings_returns_fresh_instance() -> None:
    """``get_settings`` 是每次新建实例的工厂，不是缓存单例。"""
    a = get_settings()
    b = get_settings()
    assert a is not b
    assert a.model_dump() == b.model_dump()
