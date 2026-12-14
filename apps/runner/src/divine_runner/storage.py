"""产物存储后端：本地磁盘（本地模式）与 S3/MinIO（服务端模式）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import aioboto3
from botocore.config import Config

if TYPE_CHECKING:
    from divine_runner.settings import RunnerSettings


class ArtifactStorage(Protocol):
    """产物流水线所需的最小写入接口。"""

    async def put(self, *, key: str, body: bytes, content_type: str) -> str:
        """把 ``body`` 存到 ``key``；返回写入 artifacts.url 列的 URL。"""
        ...


class LocalStorage:
    """把产物作为普通文件写到根目录下；URL 形式为 ``local://<key>``。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    async def put(self, *, key: str, body: bytes, content_type: str) -> str:
        target = (self.root / key).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError(f"Key {key!r} escapes root directory")
        target.parent.mkdir(parents=True, exist_ok=True)
        # ponytail：同步写入 —— 每步一个产物，不是热路径；
        # 若大视频被证实会阻塞，再改成 anyio.to_thread。
        target.write_bytes(body)
        return f"local://{key}"


class S3Storage:
    """通过 aioboto3 上传到任意 S3 兼容端点；URL 形式为 ``s3://bucket/key``。"""

    def __init__(self, settings: RunnerSettings) -> None:
        self._settings = settings

    async def put(self, *, key: str, body: bytes, content_type: str) -> str:
        settings = self._settings
        # 关掉客户端校验和签名 + chunked 编码。botocore 1.36+
        # 默认给 S3 put_object 带上 SHA-256 校验和与 ``aws-chunked`` 传输编码，
        # 而 moto 的 mock S3 在异步模式下无法解码这套编码
        # （它会尝试对未读取的协程体调用 ``.readline()``）。MinIO
        # 和真实 S3 都能正常接受更简单的旧式签名路径。
        s3_config = Config(
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            signature_version="s3v4",
        )
        try:
            session = aioboto3.Session()
            async with session.client(
                "s3",
                endpoint_url=settings.s3_endpoint,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
                region_name=settings.s3_region,
                config=s3_config,
            ) as client:
                await client.put_object(
                    Bucket=settings.s3_bucket, Key=key, Body=body, ContentType=content_type
                )
            return f"s3://{settings.s3_bucket}/{key}"
        except Exception as exc:
            import structlog

            log = structlog.get_logger(__name__)
            if os.environ.get("DIVINE_ALLOW_LOCAL_FALLBACK") == "1":
                log.warning(
                    "s3.put_failed_fallback_local",
                    key=key,
                    endpoint=settings.s3_endpoint,
                    error=str(exc),
                )
                return await LocalStorage(root=Path(settings.artifacts_dir)).put(
                    key=key, body=body, content_type=content_type
                )
            log.error(
                "s3.put_failed",
                key=key,
                endpoint=settings.s3_endpoint,
                error=str(exc),
            )
            raise


def make_storage(settings: RunnerSettings) -> ArtifactStorage:
    """根据 ``settings.artifacts_backend`` 选择产物后端。"""
    if settings.artifacts_backend == "local":
        return LocalStorage(root=Path(settings.artifacts_dir))
    return S3Storage(settings)
