"""AES-256-GCM 加密助手 + SQLAlchemy ``EncryptedBytes`` 列类型。

加密密钥在调用时从 ``DIVINE_ENCRYPTION_KEY``（恰好 32 字节的
urlsafe-base64）读取。下游模型（Integration.secrets、
LLMConfig.api_key、McpProvider.secrets）通过 ``EncryptedBytes`` 声明
加密列，无需重新实现密码学。见 CLAUDE.md §2.3。
"""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import LargeBinary
from sqlalchemy.types import TypeDecorator

if TYPE_CHECKING:
    from sqlalchemy.engine.interfaces import Dialect

_MISSING = "DIVINE_ENCRYPTION_KEY not set (expect 32 bytes base64)."
_WRONG_LEN = "DIVINE_ENCRYPTION_KEY must decode to 32 bytes."

_NONCE_LEN = 12


def _key() -> bytes:
    raw = os.environ.get("DIVINE_ENCRYPTION_KEY")
    if not raw:
        raise RuntimeError(_MISSING)
    key = base64.urlsafe_b64decode(raw)
    if len(key) != 32:
        raise RuntimeError(_WRONG_LEN)
    return key


def is_configured() -> bool:
    """存在可用的 ``DIVINE_ENCRYPTION_KEY``（32 字节 b64）时返回 True。

    在加密关闭时必须优雅降级的调用方（例如 SMTP 之前的
    忘记密码流程）用这个做门禁，而不是捕获
    :func:`_key` 抛出的 ``RuntimeError``。
    """
    try:
        _key()
    except RuntimeError:
        return False
    return True


def encrypt(plaintext: str, aad: bytes = b"") -> bytes:
    """把 ``plaintext`` 加密为 ``nonce || ciphertext || GCM-tag`` 字节。"""
    aes = AESGCM(_key())
    nonce = os.urandom(_NONCE_LEN)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), aad)
    return nonce + ct


def decrypt(blob: bytes, aad: bytes = b"") -> str:
    """把 ``nonce || ciphertext || GCM-tag`` 的块解密回字符串。

    被篡改或 AAD 不匹配时抛 ``cryptography.exceptions.InvalidTag``。
    """
    if not blob:
        raise ValueError("nothing to decrypt")
    aes = AESGCM(_key())
    nonce, ct = blob[:_NONCE_LEN], blob[_NONCE_LEN:]
    return aes.decrypt(nonce, ct, aad).decode("utf-8")


class EncryptedBytes(TypeDecorator[str]):
    """透明加解密字符串的 SQLAlchemy 列。

    线上存储为 ``LargeBinary``（AES-GCM ``nonce||ct||tag``）。
    Python 侧读写的是纯 ``str``。AAD 有意不在类型层面
    绑定 —— 需要 AAD 的调用方应直接调用 ``encrypt`` / ``decrypt``
    本身。
    """

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> bytes | None:
        if value is None:
            return None
        return encrypt(value)

    def process_result_value(self, value: bytes | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return decrypt(value)
