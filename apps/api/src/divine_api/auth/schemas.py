"""FastAPI-Users 路由对外暴露的 Pydantic schema。"""

import uuid
from typing import Annotated

from fastapi_users import schemas
from pydantic import BaseModel, Field, StringConstraints


class UserRead(schemas.BaseUser[uuid.UUID]):
    """用户对象的出站表示。"""

    name: str


class UserCreate(schemas.BaseUserCreate):
    """POST /auth/register 的入站载荷。"""


class UserUpdate(schemas.BaseUserUpdate):
    """fastapi-users 内置 ``PATCH /users/me`` 的入站载荷。

    只暴露 ``name``——``email``、``password`` 与 ``is_*`` 标志一律排除，防止通过公开的自助接口做未授权修改。``create_update_dict()`` 只转发子类中定义的字段，因此在这里隐藏即可。
    """

    # 隐藏父类字段，使其既不被接受也不出现在文档中。
    email: None = Field(default=None, exclude=True)
    password: None = Field(default=None, exclude=True)

    name: Annotated[
        str | None,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    ] = None


class NameUpdateRequest(BaseModel):
    """``PATCH /api/v1/auth/me`` 的入站载荷（仅 name）。"""

    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
    ]
