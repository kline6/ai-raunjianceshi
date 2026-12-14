"""工作区文件存储端点的请求/响应 schema。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class FileUploadResult(_Camel):
    """服务端存储上传对象的结果。"""

    url: str  # 持久的 s3://bucket/key——供 ingest 载荷引用
    key: str  # 工作区作用域的对象键（供后续签名/删除）
    size_bytes: int = Field(alias="sizeBytes")
    mime_type: str = Field(alias="mimeType")


class FileSignedUrl(_Camel):
    """针对自有对象的限时预签名 GET URL。"""

    url: str
    expires_in_seconds: int = Field(alias="expiresInSeconds")


class FixtureUploadItem(_Camel):
    file_name: str = Field(alias="fileName")
    base64: str
    content_type: str | None = Field(default=None, alias="contentType")


class FixtureUploadRequest(_Camel):
    files: list[FixtureUploadItem]


class FixtureUploadResponse(_Camel):
    fixture_paths: list[str] = Field(alias="fixturePaths")
    file_names: list[str] = Field(alias="fileNames")
