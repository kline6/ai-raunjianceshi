"""随包生命周期使用的、仅依赖标准库的 Divine API 客户端。

用 ``urllib`` 复刻生命周期所需的那部分 ``kline-divine-sdk`` 能力
（绑定解析、批量导入、运行 ingest、产物上传、LLM 代理），因此
``npx @kline/divine-mcp`` 开箱即可发布，宿主机零 ``pip install``。pip 安装的
SDK 仍是外部集成时更完整的客户端；此客户端的存在是为了让全新的 QA 用户第一次
运行就落到 Web UI 里，而不是悄悄跳过发布。
"""

from __future__ import annotations

import http.client
import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

# 用普通赋值而不是 PEP 695 的 `type` 语句：本模块会跑在
# 包所声明支持的 3.11 上，那里的语法解析不了它。
JSONDict = dict[str, Any]


class DivineAPIError(RuntimeError):
    """API 返回非 2xx 时抛出。携带 status 与解析后的 body。"""

    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self.body = body
        RuntimeError.__init__(self, f"Divine API error {status_code}: {body}")


class DivineClient:
    """可直接替换 SDK 客户端里面向生命周期的方法（同步、标准库）。"""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        workspace_id: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._headers: dict[str, str] = {"Accept": "application/json"}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        # 服务端把 API key 钉在它自己的工作区上，因此该请求头
        # 要么与 key 一致，要么被 403 拒绝。把
        # divine.config.json 里过期的 workspaceId 发上去（重装过，或配置在
        # 各自有工作区的多人之间共享）会让每次发布都坏掉，
        # 却没有任何收益，所以只要有 key 就以 key 为准。
        self._workspace_id = workspace_id or ""
        if workspace_id and not token:
            self._headers["X-Workspace-Id"] = workspace_id

    def __enter__(self) -> DivineClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:  # urllib 是无连接的 —— 保留只为与 SDK 对齐
        return None

    @property
    def workspace_id(self) -> str:
        return getattr(self, "_workspace_id", "") or self._headers.get("X-Workspace-Id", "")

    def get(
        self,
        path: str,
        params: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self._request("GET", path, params=params, headers=headers)

    def post(
        self,
        path: str,
        json_body: Any = None,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self._request(
            "POST", path, json_body=json_body if json_body is not None else json, headers=headers
        )

    def patch(
        self,
        path: str,
        json_body: Any = None,
        *,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self._request(
            "PATCH", path, json_body=json_body if json_body is not None else json, headers=headers
        )

    def delete(
        self,
        path: str,
        params: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self._request("DELETE", path, params=params, headers=headers)

    # -- 低层 ----------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, object] | None = None,
        json_body: JSONDict | None = None,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> object:
        url = self._base + path
        if params:
            url += "?" + urllib.parse.urlencode({k: str(v) for k, v in params.items()})
        hdrs = dict(self._headers)
        body: bytes | None = data
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read()
                if resp.status == 204 or not raw:
                    return None
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed: object = json.loads(raw)
            except ValueError:
                parsed = raw.decode("utf-8", errors="replace")
            raise DivineAPIError(exc.code, parsed) from exc

    # -- LLM 代理 ------------------------------------------------------------
    def llm_complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.2,
    ) -> str:
        body: JSONDict = {"prompt": prompt, "maxTokens": max_tokens, "temperature": temperature}
        if system is not None:
            body["system"] = system
        result = self._request("POST", "/api/v1/llm/complete", json_body=body)
        return str(result.get("content", "")) if isinstance(result, dict) else ""

    # -- 生命周期 ingest -----------------------------------------------------
    def resolve_project(
        self, *, project_id: str = "", project_slug: str = "", project_name: str = ""
    ) -> JSONDict:
        result = self._request(
            "POST",
            "/api/v1/ingest/resolve-project",
            json_body={
                "projectId": project_id,
                "projectSlug": project_slug,
                "projectName": project_name,
            },
        )
        return result if isinstance(result, dict) else {}

    def bulk_import_cases(
        self,
        *,
        project_id: str = "",
        suite_name: str,
        mode: str,
        cases: list[JSONDict],
        project_slug: str = "",
        project_name: str = "",
        mark_stale: bool = False,
    ) -> JSONDict:
        result = self._request(
            "POST",
            "/api/v1/test-cases/bulk-import",
            json_body={
                "projectId": project_id,
                "projectSlug": project_slug,
                "projectName": project_name,
                "suiteName": suite_name,
                "mode": mode,
                "cases": cases,
                "markStale": mark_stale,
            },
        )
        return result if isinstance(result, dict) else {}

    def ingest_run(
        self,
        *,
        project_id: str = "",
        suite_name: str,
        name: str,
        results: list[JSONDict],
        env: str = "staging",
        branch: str | None = None,
        commit_sha: str | None = None,
        project_slug: str = "",
        project_name: str = "",
        run_id: str = "",
        finalize: bool = True,
        coverage_summary: JSONDict | None = None,
    ) -> JSONDict:
        body: JSONDict = {
            "runId": run_id,
            "finalize": finalize,
            "projectId": project_id,
            "projectSlug": project_slug,
            "projectName": project_name,
            "suiteName": suite_name,
            "name": name,
            "env": env,
            "results": results,
        }
        if branch is not None:
            body["branch"] = branch
        if commit_sha is not None:
            body["commitSha"] = commit_sha
        if coverage_summary is not None:
            body["coverageSummary"] = coverage_summary
        result = self._request("POST", "/api/v1/runs/ingest", json_body=body)
        return result if isinstance(result, dict) else {}

    def list_suites(self, *, project_id: str = "") -> list[JSONDict]:
        path = f"/api/v1/suites?projectId={project_id}" if project_id else "/api/v1/suites"
        result = self._request("GET", path)
        return result if isinstance(result, list) else []

    def list_cases(self, *, project_id: str = "", suite_id: str = "") -> list[JSONDict]:
        params: list[str] = []
        if project_id:
            params.append(f"projectId={project_id}")
        if suite_id:
            params.append(f"suiteId={suite_id}")
        query = ("?" + "&".join(params)) if params else ""
        result = self._request("GET", f"/api/v1/test-cases{query}")
        if isinstance(result, dict):
            items = result.get("items", [])
            return items if isinstance(items, list) else []
        return result if isinstance(result, list) else []

    def get_case(self, case_id: str) -> JSONDict:
        result = self._request("GET", f"/api/v1/test-cases/{case_id}")
        return result if isinstance(result, dict) else {}

    def create_case(self, payload: JSONDict) -> JSONDict:
        result = self._request("POST", "/api/v1/test-cases", json_body=payload)
        return result if isinstance(result, dict) else {}

    def run_case(self, case_id: str) -> JSONDict:
        result = self._request("POST", f"/api/v1/test-cases/{case_id}/run")
        return result if isinstance(result, dict) else {}

    def upload_file(self, path: str, *, content_type: str | None = None) -> str:
        """以有界内存把 multipart 字节流式传到 ``/api/v1/files``。

        证据文件可能高达数百 MiB。过去拼接 ``head + file + tail`` 会在 MCP
        进程里占用约两倍文件大小的内存，让大运行看起来像卡死。``http.client``
        让这个仅依赖标准库的包可以按固定大小分块发送，同时仍提供 FastAPI
        期望的 Content-Length。
        """
        ct = content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        boundary = uuid.uuid4().hex
        name = os.path.basename(path).replace('"', "_")
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: {ct}\r\n\r\n"
        ).encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        parsed = urllib.parse.urlsplit(self._base + "/api/v1/files")
        connection_type = (
            http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        )
        if parsed.hostname is None:
            raise ValueError(f"invalid Divine API URL: {self._base!r}")
        connection = connection_type(parsed.hostname, parsed.port, timeout=self._timeout)
        request_path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        size = os.path.getsize(path)
        try:
            connection.putrequest("POST", request_path)
            for key, value in self._headers.items():
                connection.putheader(key, value)
            connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            connection.putheader("Content-Length", str(len(head) + size + len(tail)))
            connection.endheaders()
            connection.send(head)
            with open(path, "rb") as fh:
                connection.send(fh)
            connection.send(tail)
            response = connection.getresponse()
            raw = response.read()
        finally:
            connection.close()
        try:
            result: object = json.loads(raw) if raw else None
        except ValueError:
            result = raw.decode("utf-8", errors="replace")
        if not 200 <= response.status < 300:
            raise DivineAPIError(response.status, result)
        if not isinstance(result, dict):
            raise DivineAPIError(0, "unexpected upload response")
        return str(result["url"])
