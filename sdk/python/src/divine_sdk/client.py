"""同步的 Divine API 客户端（M4-5）。"""

from __future__ import annotations

import time
from typing import Any

import httpx

JSONDict = dict[str, Any]


class DivineAPIError(RuntimeError):
    """API 响应非 2xx 时抛出。携带状态码 + 已解析的响应体。"""

    def __init__(self, status_code: int, body: object) -> None:
        super().__init__(f"Divine API error {status_code}: {body}")
        self.status_code = status_code
        self.body = body


class DivineClient:
    """Divine REST API 之上的带类型 httpx 客户端。

    参数：
        base_url: Divine API 的根 URL，例如 ``https://divine.example``。
        token: Bearer token（会话 JWT / API token）。
        workspace_id: 每次请求都作为 ``X-Workspace-Id`` 发送。
        timeout: 单请求超时秒数。
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        workspace_id: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        headers: dict[str, str] = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if workspace_id:
            headers["X-Workspace-Id"] = workspace_id
        self._http = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)

    def __enter__(self) -> DivineClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # -- 底层 ----------------------------------------------------------
    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._http.request(method, path, **kwargs)
        if resp.status_code >= 400:
            try:
                body: object = resp.json()
            except ValueError:
                body = resp.text
            raise DivineAPIError(resp.status_code, body)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    # -- 健康 / 能力 -------------------------------------------------------
    def health(self) -> JSONDict:
        return self._request("GET", "/health")

    def capabilities(self) -> JSONDict:
        return self._request("GET", "/capabilities")

    # -- 测试用例 -----------------------------------------------------------
    def list_cases(self, *, limit: int = 50) -> list[JSONDict]:
        page = self._request("GET", "/api/v1/test-cases", params={"limit": limit})
        items = page.get("items", []) if isinstance(page, dict) else []
        return [i for i in items if isinstance(i, dict)]

    def search_cases(self, query: str, *, limit: int = 10) -> list[JSONDict]:
        return self._request(
            "GET", "/api/v1/test-cases/search", params={"q": query, "limit": limit}
        )

    # -- 执行 ---------------------------------------------------------------
    def create_run(self, *, case_id: str) -> JSONDict:
        return self._request("POST", f"/api/v1/test-cases/{case_id}/runs")

    def create_run_selection(
        self,
        *,
        project_id: str,
        name: str,
        case_ids: list[str],
        branch: str | None = None,
    ) -> JSONDict:
        """通过 ``POST /runs`` 触发多用例执行（项目 + 用例选择）。"""
        body: JSONDict = {
            "projectId": project_id,
            "name": name,
            "selection": [{"caseId": cid} for cid in case_ids],
        }
        if branch is not None:
            body["branch"] = branch
        return self._request("POST", "/api/v1/runs", json=body)

    def get_run(self, run_id: str) -> JSONDict:
        return self._request("GET", f"/api/v1/runs/{run_id}")

    def wait_for_run(
        self, run_id: str, *, poll_interval: float = 2.0, timeout: float = 600.0
    ) -> JSONDict:
        """轮询执行，直到它到达终态或 ``timeout`` 到期。"""
        deadline = time.monotonic() + timeout
        terminal = {"PASSED", "FAILED", "CANCELLED", "ERROR"}
        while True:
            run = self.get_run(run_id)
            status = str(run.get("status", "")).upper()
            if status in terminal or time.monotonic() >= deadline:
                return run
            time.sleep(poll_interval)

    # -- LLM 代理（生命周期富化 / 代码生成）---------------------------
    def llm_complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.2,
    ) -> str:
        """通过工作区活跃 LLM 做一次性补全（密钥在服务端）。

        工作区未配置 LLM（ZERO 层级）时抛 status 409 的 :class:`DivineAPIError`
        —— 调用方随之降级到确定性路径。
        返回补全文本。
        """
        body: JSONDict = {
            "prompt": prompt,
            "maxTokens": max_tokens,
            "temperature": temperature,
        }
        if system is not None:
            body["system"] = system
        result = self._request("POST", "/api/v1/llm/complete", json=body)
        return str(result.get("content", ""))

    # -- 生命周期摄入（阶段 2）-----------------------------------------
    def resolve_project(
        self,
        *,
        project_id: str = "",
        project_slug: str = "",
        project_name: str = "",
    ) -> JSONDict:
        """校验/修复项目绑定，且不创建任何东西。

        返回 ``{"status": "valid"|"repaired"|"missing", "projectId": ...,
        "matchedBy": ..., "candidates": [...]}``。
        """
        body: JSONDict = {
            "projectId": project_id,
            "projectSlug": project_slug,
            "projectName": project_name,
        }
        return self._request("POST", "/api/v1/ingest/resolve-project", json=body)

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
        """Upsert 某个套件的生成用例 + 步骤（按 sourceRef 幂等）。

        目标项目：传 ``project_id``，或传 ``project_slug``（+ 可选
        展示名），服务端会在工作区内找到或创建它。
        ``mark_stale=True`` 把本次生成中缺失的 MCP 用例标为 STALE。
        """
        body: JSONDict = {
            "projectId": project_id,
            "projectSlug": project_slug,
            "projectName": project_name,
            "suiteName": suite_name,
            "mode": mode,
            "cases": cases,
            "markStale": mark_stale,
        }
        return self._request("POST", "/api/v1/test-cases/bulk-import", json=body)

    def upload_file(self, path: str, *, content_type: str | None = None) -> str:
        """把本地文件上传到工作区对象存储；返回其 s3:// URL。

        S3 凭据由服务端持有 —— 客户端只需要自己的 API key。
        生命周期发布方用它上传执行录像 + 逐步骤截图，因此
        客户端侧不需要任何 ``DIVINE_S3_*`` 环境变量。
        """
        import mimetypes
        import os

        ct = content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            result = self._request(
                "POST",
                "/api/v1/files",
                files={"file": (os.path.basename(path), fh, ct)},
            )
        url: str = result["url"]
        return url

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
    ) -> JSONDict:
        """记录一次已完成的执行（不走 ARQ 执行）。

        目标项目与 :meth:`bulk_import_cases` 一致 —— 传 id，或
        按 ``project_slug`` 找到或创建。
        """
        body: JSONDict = {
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
        return self._request("POST", "/api/v1/runs/ingest", json=body)

    # -- mcp ----------------------------------------------------------------
    def list_mcp_providers(self) -> list[JSONDict]:
        result = self._request("GET", "/api/v1/mcp/providers")
        if isinstance(result, list):
            return [r for r in result if isinstance(r, dict)]
        items = result.get("items", []) if isinstance(result, dict) else []
        return [i for i in items if isinstance(i, dict)]
