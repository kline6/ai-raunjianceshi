"""Cursor 编解码测试（不需要 DB）。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from divine_db.repositories.cursor import (
    InvalidCursorError,
    decode_cursor,
    encode_cursor,
)


def test_cursor_roundtrip() -> None:
    ts = datetime(2026, 5, 28, 12, 30, 45, 123456, tzinfo=UTC)
    cuid = "abc123def456"
    token = encode_cursor(ts, cuid)
    decoded_ts, decoded_id = decode_cursor(token)
    assert decoded_ts == ts
    assert decoded_id == cuid


@pytest.mark.parametrize(
    "bad",
    [
        "not-base64-$$$",
        "",
        "e30=",  # "{}" 的 base64 —— 合法 JSON，但缺键
        "bm90LWpzb24=",  # "not-json" 的 base64
    ],
)
def test_cursor_malformed_raises(bad: str) -> None:
    with pytest.raises(InvalidCursorError):
        decode_cursor(bad)
