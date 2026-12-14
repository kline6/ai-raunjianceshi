"""只读路由共用的游标辅助函数。

路由把不透明的 ``?cursor`` 令牌解码成仓库层期望的 ``(created_at, id)`` 键集
（令牌格式错误时抛 400），再把仓库返回的 ``next_cursor`` 键集重新编码
为不透明令牌放入响应。集中放在一处，意味着每个分页端点
都遵循同一条「坏游标即 400」的规则。
"""

from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException, status
from divine_db.repositories.cursor import InvalidCursorError, decode_cursor, encode_cursor

Keyset = tuple[datetime, str]


def decode_cursor_or_400(cursor: str | None) -> Keyset | None:
    """把不透明游标解码成键集；格式错误时返回 400。"""
    if cursor is None:
        return None
    try:
        return decode_cursor(cursor)
    except InvalidCursorError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid cursor"
        ) from exc


def encode_next(next_keyset: Keyset | None) -> str | None:
    """把仓库的 ``next_cursor`` 键集编码回不透明令牌（或 None）。"""
    return encode_cursor(*next_keyset) if next_keyset is not None else None
