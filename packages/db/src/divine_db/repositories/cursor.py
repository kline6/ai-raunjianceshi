"""不透明的 keyset 分页游标编解码器。

线上格式是一个 URL 安全的 base64 字符串，包裹一个小 JSON 对象
``{"ts": <iso8601>, "id": <cuid>}``。调用方从不解析游标 —— 而是
原样传回，由仓储解码成用于 ``WHERE (created_at, id) < (?, ?)``
谓词的 ``(created_at, id)`` keyset 元组。

"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime


class InvalidCursorError(ValueError):
    """游标字符串无法解码成 keyset 元组时抛出。"""


def encode_cursor(ts: datetime, id: str) -> str:
    """把 ``(created_at, id)`` keyset 编码为不透明的 base64 令牌。"""
    payload = json.dumps({"ts": ts.isoformat(), "id": id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii")


def decode_cursor(token: str) -> tuple[datetime, str]:
    """把不透明的 base64 令牌解码回 ``(created_at, id)`` keyset。

    对任何畸形输入（坏 base64、坏 JSON、缺键、
    或无法解析的时间戳）抛 ``InvalidCursorError``。

    """
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidCursorError(f"malformed cursor: {token!r}") from exc

    if not isinstance(data, dict) or "ts" not in data or "id" not in data:
        raise InvalidCursorError(f"malformed cursor payload: {token!r}")

    ts_raw = data["ts"]
    id_raw = data["id"]
    if not isinstance(ts_raw, str) or not isinstance(id_raw, str):
        raise InvalidCursorError(f"malformed cursor fields: {token!r}")

    try:
        ts = datetime.fromisoformat(ts_raw)
    except ValueError as exc:
        raise InvalidCursorError(f"malformed cursor timestamp: {token!r}") from exc

    return ts, id_raw
