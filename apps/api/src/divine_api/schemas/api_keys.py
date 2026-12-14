"""程序化 API 密钥的 Pydantic DTO（docs/API.md §3.x）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from divine_shared.domain.enums import LlmStatus


class ApiKeyCreateRequest(BaseModel):
    """为当前工作区创建密钥。"""

    name: str = Field(min_length=1, max_length=120)
    # 可选的有效期（天）；不传则密钥永不过期。
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyItem(BaseModel):
    """管理列表中的一个密钥。

    ``key`` 携带从 AES-GCM 列解密出的完整明文令牌，
    以便管理员重新复制。对在加密列出现之前创建的密钥则为 ``None``。
    正因如此，列表端点才做管理员门禁。
    """

    id: str
    name: str
    key_prefix: str
    key: str | None = None
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class ApiKeyList(BaseModel):
    items: list[ApiKeyItem]


class ApiKeyCreated(ApiKeyItem):
    """仅在创建时返回一次——这也是明文密钥唯一一次被暴露。"""

    key: str


class ApiKeyWhoami(BaseModel):
    """校验探测结果：该密钥认证到哪个工作区。"""

    workspace_id: str
    key_id: str
    key_name: str
    llm_status: LlmStatus = Field(alias="llmStatus")

    model_config = ConfigDict(populate_by_name=True)
