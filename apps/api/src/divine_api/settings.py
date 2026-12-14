"""从环境变量取得的进程级配置。"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from divine_core.chatgpt_oauth import DEFAULT_CLIENT_ID
from divine_core.google_oauth import DEFAULT_CLIENT_ID as GOOGLE_DEFAULT_CLIENT_ID
from divine_core.google_oauth import DEFAULT_CLIENT_SECRET as GOOGLE_DEFAULT_CLIENT_SECRET


class Settings(BaseSettings):
    """API 进程的顶层配置。"""

    model_config = SettingsConfigDict(
        env_prefix="DIVINE_",
        env_file=None,
        extra="ignore",
        case_sensitive=False,
    )

    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=4000)
    web_url: str = Field(default="http://localhost:3000")
    api_url: str = Field(default="http://localhost:4000")

    # 部署模式。"server" = ARQ/Redis + Postgres/S3（默认）。"local" =
    # SQLite + 磁盘 + 进程内 supervisor（无 Redis）。环境变量：DIVINE_MODE
    mode: Literal["server", "local"] = Field(default="server")
    log_level: str = Field(default="INFO")

    # 认证 / OAuth —— FastAPI-Users + Google OAuth 所需
    auth_secret: str = Field(default="dev-secret-change-me")
    database_url: str = Field(default="postgresql+asyncpg://divine:divine@localhost:5432/divine")
    oauth_google_client_id: str = Field(default="")
    oauth_google_client_secret: str = Field(default="")
    # 使用 ChatGPT 登录（设置 → LLM 服务商）。默认使用 Codex CLI 的
    # 公开客户端，也是认证服务唯一接受其重定向 URI 的那个；
    # 持有自己客户端的运维者可在此覆盖。
    chatgpt_oauth_client_id: str = Field(default=DEFAULT_CLIENT_ID)
    # LLM 服务商侧的使用 Google 登录（设置 -> LLM 服务商）。
    # 刻意**不**复用上面的 ``oauth_google_client_*``：那个客户端用于让用户
    # 登录 Divine，属于 Web 应用注册。这一个驱动
    # 回环重定向并申请 cloud-platform 权限，因此必须是桌面应用
    # 客户端。默认使用 Gemini CLI 的公开客户端，使登录开箱即可
    # 使用；持有自己桌面应用客户端的运维者可在此覆盖
    # 这两项。Google 明确说明桌面客户端的“secret”并不
    # 保密——真正保障流程安全的是 PKCE。
    llm_google_oauth_client_id: str = Field(default=GOOGLE_DEFAULT_CLIENT_ID)
    llm_google_oauth_client_secret: str = Field(default=GOOGLE_DEFAULT_CLIENT_SECRET, repr=False)
    # Antigravity 自带一个内置客户端（见 divine_core.code_assist）；
    # 这里的配置只用于覆盖它，供注册了自己桌面应用的运维者使用。
    llm_antigravity_oauth_client_id: str = Field(default="")
    llm_antigravity_oauth_client_secret: str = Field(default="", repr=False)
    superadmin_email: str = Field(default="")
    superadmin_password: str = Field(default="", repr=False)
    superadmin_workspace_name: str = Field(default="Default Workspace")
    invite_ttl_hours: int = Field(default=168)

    # 会话 cookie 安全性。纯 HTTP 本地开发时用 ``False``；生产
    # 环境在 HTTPS 之后**必须**设置 ``DIVINE_COOKIE_SECURE=true``，使 cookie 只
    # 经 TLS 发送。构造 FastAPI-Users :class:`CookieTransport` 时
    # 由 :mod:`divine_api.auth.manager` 读取。
    cookie_secure: bool = Field(default=False)

    # 产物下载使用的 S3 / MinIO 目标。预签名端点
    # （``GET /runs/:id/artifacts/:id``）就是用这些凭证签发的。
    # 默认值指向 docker-compose 的开发 MinIO；生产环境经
    # 环境变量覆盖。与 :class:`RunnerSettings` 保持镜像，使两个进程可以
    # 共用同一套 ``DIVINE_S3_*``，无需重复声明相同环境变量。
    s3_endpoint: str = Field(default="http://localhost:9000")
    s3_public_endpoint: str | None = Field(default=None)
    s3_force_gateway: bool = Field(default=False)
    s3_bucket: str = Field(default="divine-artifacts")
    s3_access_key: str = Field(default="minioadmin")
    s3_secret_key: str = Field(default="minioadmin")
    s3_region: str = Field(default="us-east-1")

    # 本地模式（无 S3）：``local://`` 产物键解析到的根目录
    artifacts_dir: str = Field(default=".divine/artifacts")

    @model_validator(mode="after")
    def _resolve_data_dir_artifacts(self) -> Settings:
        import os
        from pathlib import Path

        if self.artifacts_dir == ".divine/artifacts":
            data_dir = os.environ.get("DIVINE_DATA_DIR")
            if data_dir and Path(f"{data_dir}/artifacts").is_dir():
                self.artifacts_dir = f"{data_dir}/artifacts"
        return self


def get_settings() -> Settings:
    """返回新的 Settings 实例（从环境变量解析）。"""
    return Settings()
