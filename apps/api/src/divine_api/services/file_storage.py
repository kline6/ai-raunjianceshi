"""生命周期 / MCP 上传的服务端对象存储。

让持 API 密钥的客户端（生命周期发布者、IDE 的 MCP 服务器、CI）把
产物字节——视频、按步骤截图——推入平台对象存储，
而**不必自己持有**任何 ``DIVINE_S3_*`` 凭证。服务端拥有 S3
配置；客户端只持有自己的 API 密钥。这样对象存储密钥就不会
散落在每个 ``.mcp.json`` / CI 环境里。

每个对象都按调用方工作区加命名空间
（``uploads/<workspace_id>/…``），使一个密钥只能为自己的
上传签名或删除——读/删路径会拒绝该前缀之外的任何键。
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import time
import uuid
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import quote, unquote, urlparse

import aioboto3
import anyio

from divine_api.settings import get_settings

SIGNED_URL_TTL_SECONDS = 3600
UPLOAD_ROOT = "uploads"


def is_internal_s3_endpoint(endpoint_url: str) -> bool:
    """S3 端点为内部/Docker/私有地址时返回 True。

        识别：
        - localhost、127.0.0.1、[::1]、0.0.0.0
        - 不含点的主机名（如 'minio' 这类 Docker 服务名）
        - 以 .local 或 .internal 结尾的主机名
        - RFC1918 私有 IPv4 地址（10.0.0.0/8、172.16.0.0/12、192.168.0.0/16）
        - 链路本地（169.254.0.0/16）与 IPv6 回环 / 唯一本地地址
    """
    if not endpoint_url or not isinstance(endpoint_url, str):
        return False
    try:
        endpoint_url = endpoint_url.strip()
        if "://" not in endpoint_url:
            endpoint_url = f"http://{endpoint_url}"
        parsed = urlparse(endpoint_url)
        hostname = parsed.hostname
        if not hostname:
            return False
        hostname = hostname.lower()
        if hostname in {"localhost", "minio"}:
            return True
        if hostname.endswith((".local", ".internal")):
            return True
        if "." not in hostname and not hostname.startswith("["):
            return True
        try:
            raw_ip = hostname.strip("[]")
            ip = ipaddress.ip_address(raw_ip)
            return bool(ip.is_loopback or ip.is_private or ip.is_unspecified or ip.is_link_local)
        except ValueError:
            return False
    except Exception:
        return False


def _derive_media_token_key(secret: str) -> bytes:
    """从 auth_secret 派生一个域分隔的媒体令牌 HMAC 密钥。"""
    return hmac.new(secret.encode(), b"divine-media-token-v1", hashlib.sha256).digest()


def create_media_token(
    run_id: str,
    artifact_id: str,
    workspace_id: str,
    expires_at: int,
    *,
    secret: str | None = None,
) -> str:
    """为原始产物流式下载创建防篡改的 HMAC 令牌。"""
    raw_secret = secret if secret is not None else get_settings().auth_secret
    key = _derive_media_token_key(raw_secret)
    payload = (
        f"{len(run_id)}:{run_id}:{len(artifact_id)}:{artifact_id}:"
        f"{len(workspace_id)}:{workspace_id}:{expires_at}"
    ).encode()
    sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return f"{expires_at}.{sig}"


def verify_media_token(
    token: str | None,
    run_id: str,
    artifact_id: str,
    workspace_id: str,
    *,
    expires_at: int | None = None,
    secret: str | None = None,
) -> bool:
    """针对执行、产物、工作区与过期时间校验媒体令牌 HMAC。"""
    if not token or not isinstance(token, str):
        return False
    try:
        exp: int
        sig: str
        if "." in token:
            exp_part, sig = token.split(".", 1)
            exp = int(exp_part)
            if expires_at is not None and exp != expires_at:
                return False
        elif expires_at is not None:
            exp = expires_at
            sig = token
        else:
            return False

        current_ts = int(time.time())
        if current_ts > exp:
            return False

        raw_secret = secret if secret is not None else get_settings().auth_secret
        key = _derive_media_token_key(raw_secret)
        expected_payload = (
            f"{len(run_id)}:{run_id}:{len(artifact_id)}:{artifact_id}:"
            f"{len(workspace_id)}:{workspace_id}:{exp}"
        ).encode()
        expected_sig = hmac.new(key, expected_payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected_sig)
    except Exception:
        return False


def local_path(key: str) -> Path:
    """按工作区限定的键在 ``artifacts_dir`` 下解析到的绝对路径。

        上传与执行器的产物根目录共用，使现有的 ``local://``
        读取路径（``GET /runs/:id/artifacts/:id/raw``）无需改动即可提供它们。
    """
    root = Path(get_settings().artifacts_dir).resolve()
    target = (root / key).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Key {key!r} escapes artifacts directory")
    return target


def workspace_prefix(workspace_id: str) -> str:
    """把每个对象限定到一个工作区的 S3 键前缀。"""
    return f"{UPLOAD_ROOT}/{workspace_id}/"


def key_in_workspace(key: str, workspace_id: str) -> bool:
    """``key`` 是工作区前缀下形状良好的对象时返回 True。"""
    prefix = workspace_prefix(workspace_id)
    if not key.startswith(prefix):
        return False
    unquoted = key
    for _ in range(3):
        next_unquoted = unquote(unquoted)
        if next_unquoted == unquoted:
            break
        unquoted = next_unquoted
    return ".." not in unquoted and "\\" not in unquoted and "\x00" not in unquoted


def object_id(key: str) -> str:
    """键的短（≤64 字符）id——uuid 片段，用于审计 ``resource_id``。"""
    parts = key.split("/")
    return parts[2] if len(parts) >= 3 else key[:64]


def _safe_name(name: str) -> str:
    """把客户端文件名收敛为安全的基本名（无路径、无分隔符）。"""
    base = name.replace("\\", "/").split("/")[-1]
    cleaned = "".join(c for c in base if c.isalnum() or c in "._-")
    return cleaned or "file"


async def upload(
    *, workspace_id: str, filename: str, data: bytes, content_type: str
) -> tuple[str, str, int]:
    """把字节存到工作区前缀下；返回 ``(url, key, size)``。

        ``server`` 模式把对象放进 S3 并返回 ``s3://`` URL。``local``
        模式（npx 打包——无 MinIO）写到 ``artifacts_dir`` 下并返回
        ``local://`` URL，执行器产物路由已经知道如何提供它。
    """
    return await upload_fileobj(
        workspace_id=workspace_id,
        filename=filename,
        source=BytesIO(data),
        size=len(data),
        content_type=content_type,
    )


async def upload_fileobj(
    *,
    workspace_id: str,
    filename: str,
    source: BinaryIO,
    size: int,
    content_type: str,
) -> tuple[str, str, int]:
    """存储可寻址流，而不把它具体化成一个大 ``bytes``。

        Starlette 会把大型 multipart 分块溢写到磁盘。保持该流完整
        能为本地 SQLite/磁盘安装与 S3 部署同时约束 API 内存。
    """
    settings = get_settings()
    key = f"{workspace_prefix(workspace_id)}{uuid.uuid4().hex}/{_safe_name(filename)}"
    if settings.mode == "local":
        path = local_path(key)
        source.seek(0)

        def _copy() -> None:
            import shutil

            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as destination:
                shutil.copyfileobj(source, destination, length=1024 * 1024)

        await anyio.to_thread.run_sync(_copy)
        return f"local://{key}", key, size
    source.seek(0)
    async with aioboto3.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    ) as client:
        await client.put_object(
            Bucket=settings.s3_bucket, Key=key, Body=source, ContentType=content_type
        )
    return f"s3://{settings.s3_bucket}/{key}", key, size


async def presign_get(key: str) -> str:
    """为调用方已拥有的对象返回 GET URL。

        ``server`` 模式向 S3 预签名；``local`` 模式没有预签名，
        因此返回同一 API 上的原始流式路由（该处有鉴权门禁）。
    """
    settings = get_settings()
    if settings.mode == "local":
        return f"/api/v1/files/raw?key={quote(key, safe='')}"
    return await presign_s3_get(
        settings.s3_bucket,
        key,
        expires_in=SIGNED_URL_TTL_SECONDS,
    )


async def presign_s3_get(bucket: str, key: str, *, expires_in: int) -> str:
    """使用 API 的标准 S3 配置生成下载 URL。"""
    settings = get_settings()
    endpoint = settings.s3_public_endpoint or settings.s3_endpoint
    async with aioboto3.Session().client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    ) as client:
        url: str = await client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=expires_in,
        )
    return url


async def get_s3_object_meta(bucket: str, key: str) -> tuple[int, str, str | None]:
    """返回 S3 对象的 (size_bytes, mime_type, etag)。"""
    settings = get_settings()
    async with aioboto3.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    ) as client:
        resp = await client.head_object(Bucket=bucket, Key=key)
        size = int(resp.get("ContentLength", 0))
        content_type = str(resp.get("ContentType") or "application/octet-stream")
        etag = resp.get("ETag")
        if etag:
            etag = etag.strip('"')
        return size, content_type, etag


async def stream_s3_artifact(
    bucket: str,
    key: str,
    start_byte: int = 0,
    end_byte: int | None = None,
    chunk_size: int = 64 * 1024,
) -> AsyncIterator[bytes]:
    """直接从 S3 流式输出分块的异步生成器。"""
    settings = get_settings()
    get_kwargs: dict[str, Any] = {"Bucket": bucket, "Key": key}
    if start_byte > 0 or end_byte is not None:
        range_header = f"bytes={start_byte}-"
        if end_byte is not None:
            range_header += f"{end_byte}"
        get_kwargs["Range"] = range_header

    async with aioboto3.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    ) as client:
        resp = await client.get_object(**get_kwargs)
        if "Range" in get_kwargs and "ContentRange" in resp:
            content_range = str(resp["ContentRange"])
            if not content_range.startswith(f"bytes {start_byte}-"):
                raise RuntimeError(
                    f"S3 ContentRange mismatch: expected bytes {start_byte}-..., got {content_range}"
                )
        stream = resp["Body"]
        async with stream:
            while True:
                chunk = await stream.read(chunk_size)
                if not chunk:
                    break
                yield chunk


async def read_bytes(url: str) -> bytes | None:
    """从产物存储的 URL 读取其原始字节。

        处理平台写入的三种 scheme：``local://<key>``（npx/磁盘）、
        ``file://<abs-path>``（执行器本地产物）与 ``s3://<bucket>/<key>``
        （对象存储）。对象缺失时返回 ``None``——嵌入证据的调用方
        应退化为「没有截图」，绝不要 500。
    """
    settings = get_settings()
    root = Path(settings.artifacts_dir).resolve()  # noqa: ASYNC240——仅元数据，本地文件系统

    if url.startswith("file://"):
        raw_path = url[len("file://") :]
        for _ in range(3):
            next_unquoted = unquote(raw_path)
            if next_unquoted == raw_path:
                break
            raw_path = next_unquoted
        if "\x00" in raw_path:
            return None
        target = Path(raw_path).resolve()  # noqa: ASYNC240——仅元数据，本地文件系统
        if not target.is_relative_to(root):
            return None
        return await _read_local(target)

    if url.startswith("local://"):
        raw_key = url[len("local://") :]
        for _ in range(3):
            next_unquoted = unquote(raw_key)
            if next_unquoted == raw_key:
                break
            raw_key = next_unquoted
        if "\x00" in raw_key:
            return None
        try:
            target = local_path(raw_key)
        except ValueError:
            return None
        return await _read_local(target)

    if url.startswith("s3://"):
        _, _, rest = url.partition("s3://")
        bucket, _, key = rest.partition("/")
        if bucket != settings.s3_bucket:
            return None
        if ".." in key or "\\" in key or not key.startswith(("runs/", "uploads/")):
            return None
        async with aioboto3.Session().client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
        ) as client:
            try:
                obj = await client.get_object(Bucket=bucket, Key=key)
                async with obj["Body"] as stream:
                    data: bytes = await stream.read()
                return data
            except Exception:  # 对象缺失/被拒 → 优雅降级
                return None
    return None


async def _read_local(path: Path) -> bytes | None:
    def _read() -> bytes | None:
        try:
            return path.read_bytes()
        except OSError:
            return None

    return await anyio.to_thread.run_sync(_read)


async def delete(key: str) -> None:
    """删除一个已拥有的对象。"""
    settings = get_settings()
    if settings.mode == "local":
        local_path(key).unlink(missing_ok=True)
        return
    async with aioboto3.Session().client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
    ) as client:
        await client.delete_object(Bucket=settings.s3_bucket, Key=key)
