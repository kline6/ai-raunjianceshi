"""把生命周期结果发布到运行中的 Divine（方案 A —— REST ingest）。

构造批量导入（用例 + 步骤 + 源码）与运行 ingest（已完成的运行 + 每步结果 +
录像/截图产物）两份载荷，再通过随包的标准库客户端
（:mod:`divine_lifecycle.http_client`）发送 —— 宿主机无需 pip install，
因此 ``npx @kline/divine-mcp`` 开箱即可发布。若服务器不可用，发布降级为
干净的 ``{"published": False, "reason": ...}``，而不是让运行失败。
"""

from __future__ import annotations

import os
import re
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from divine_lifecycle.config import Config
    from divine_lifecycle.http_client import DivineClient
    from divine_lifecycle.models import PlanCase, RunSummary, TestResult
    from divine_lifecycle.paths import Paths
    from divine_lifecycle.retest import BindingResult


class Uploader(Protocol):
    """发布器所需的最小上传接口（由 DivineClient 满足）。

    产物通过 API 走 —— 服务器持有 S3 凭证，因此生命周期/MCP 客户端
    不需要自己拥有 ``DIVINE_S3_*`` 环境变量。
    """

    def upload_file(self, path: str, *, content_type: str | None = None) -> str: ...


_PRIORITY = {"High": "P1", "Medium": "P2", "Low": "P3"}
_MIME = {".webm": "video/webm", ".png": "image/png", ".jpg": "image/jpeg"}
_CREDENTIAL_REPLACEMENTS = {
    "USERNAME": 'USERNAME = os.environ.get("DIVINE_TEST_USERNAME", "")\n',
    "PASSWORD": 'PASSWORD = os.environ.get("DIVINE_TEST_PASSWORD", "")\n',
}

# PlanCase.title 是生成的测试函数 slug（代码生成产出
# ``test_<title>``），因此人类可读的展示标题在发布层铸造：
# ``slug`` 承载技术键，``title`` 承载可读句子。
# 对标 divine_shared.text.humanize_slug（生命周期仍只用标准库）。
_ACRONYMS = frozenset({"api", "url", "id", "ui", "ux", "http", "sql", "ok", "sso", "mcp"})


def _humanize(slug: str) -> str:
    words = list(filter(None, re.split(r"[-_\s]+", slug.strip())))
    if not words:
        return slug.strip()
    first, *rest = words
    head = first.upper() if first.lower() in _ACRONYMS else first.capitalize()
    tail = [word.upper() if word.lower() in _ACRONYMS else word.lower() for word in rest]
    return " ".join((head, *tail))


def _suite_name(config: Config) -> str:
    return config.publish.suite_name or f"{config.project_name} {config.mode.value}"


def _sanitize_automation_code(code: str) -> str:
    """阻止修复前生成器嵌入的凭证进入数据库。"""
    lines = code.splitlines(keepends=True)
    replaced = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if "os.environ" in stripped:
            continue
        name = stripped.partition(" ")[0]
        replacement = _CREDENTIAL_REPLACEMENTS.get(name)
        if replacement is not None and stripped.startswith(f"{name} ="):
            lines[index] = replacement
            replaced = True
    sanitized = "".join(lines)
    if replaced and not any(line.strip() == "import os" for line in lines):
        sanitized = "import os\n" + sanitized
    return sanitized


def _case_payloads(cases: list[PlanCase], paths: Paths) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for c in cases:
        code = ""
        if c.automation_file:
            fp = paths.test_file(c.automation_file)
            if fp.is_file():
                code = _sanitize_automation_code(fp.read_text(encoding="utf-8"))
        out.append(
            {
                "sourceRef": c.source_ref,
                # ``name`` 保持为 slug —— 它是服务器对
                # 标题/slug 拆分之前发布的行的幂等匹配键。
                "name": c.title,
                "slug": c.title,
                "title": _humanize(c.title),
                "description": c.description,
                # 生命周期用例由 MCP 原生的 plan/run 循环产出，因此
                # 它们出现在 MCP 过滤器下（而不是通用的 IMPORT 桶）。
                "source": "MCP",
                "priority": _PRIORITY.get(c.priority.value, "P2"),
                "category": c.category,
                "tags": list(c.tags),
                "automationFilePath": c.automation_file,
                "automationCode": code,
                "generatedBy": "divine-lifecycle",
                "testingApproach": c.testing_approach.value,
                "testLevel": c.test_level.value,
                "framework": c.framework or None,
                "strategyRef": c.strategy_ref or None,
                "steps": _case_step_payloads(c),
            }
        )
    return out


def _case_step_payloads(case: PlanCase) -> list[dict[str, object]]:
    return [
        {
            "order": index + 1,
            "action": step.description,
            "expected": step.description if step.type == "assertion" else "",
            "code": None,
        }
        for index, step in enumerate(case.steps)
    ]


def _resolve_url(client: Uploader, path: str, mime: str) -> str:
    """通过 API 上传产物（存储凭证归服务器所有 —— 本地磁盘、S3 或 MinIO），
    并返回持久 URL。这里刻意不做删除：没有对应运行结果 DB 提交的上传是
    孤儿，不是完成的发布。``PublishSession.append`` 只在两个操作都成功后
    才清理暂存证据。上传抖动时本地文件保留，并返回跨平台的 ``file://`` 引用。"""
    try:
        return client.upload_file(path, content_type=mime)
    except Exception:  # 绝不因为上传抖动而让发布失败
        return Path(path).resolve().as_uri()  # 在所有操作系统上给出正确的 file:// URI


def _artifact(client: Uploader, path: str, kind: str) -> dict[str, object] | None:
    if not path or not os.path.isfile(path):
        return None
    ext = os.path.splitext(path)[1].lower()
    mime = _MIME.get(ext, "application/octet-stream")
    size = os.path.getsize(path)
    return {
        "kind": kind,
        "url": _resolve_url(client, path, mime),
        "mimeType": mime,
        "sizeBytes": size,
    }


def _result_payloads(
    client: Uploader,
    summary: RunSummary,
    cases: list[PlanCase],
    classifications: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    kinds = classifications or {}
    return [
        _result_payload(client, result, cases, kinds.get(result.test_id, ""))
        for result in summary.results
    ]


def _result_payload(
    client: Uploader,
    result: TestResult,
    cases: list[PlanCase],
    classification: str = "",
) -> dict[str, object]:
    """上传并整形恰好一个已完成的测试结果。"""
    ref_by_id = {case.id: case.source_ref for case in cases}
    name_by_id = {case.id: case.title for case in cases}
    # 用例层面现在只带视频；截图按步骤挂（每个
    # run_step 有自己的 SCREENSHOT），所以“最终截图”是多余的。
    artifacts = [
        artifact
        for artifact in (_artifact(client, result.video_path, "VIDEO"),)
        if artifact is not None
    ]
    slug = name_by_id.get(result.test_id, result.title)
    return {
        "name": slug,
        "slug": slug,
        "sourceRef": ref_by_id.get(result.test_id, result.test_id),
        "outcome": result.status.value,
        "durationMs": result.duration_ms,
        "error": result.error,
        "failureKind": classification,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "steps": [
            {
                "order": step.index,
                "type": step.type,
                "description": step.description,
                "outcome": step.status.value,
                # 每步截图，上传以便 Web 端签名并展示。
                "screenshot": (
                    _resolve_url(client, step.screenshot_path, "image/png")
                    if step.screenshot_path and os.path.isfile(step.screenshot_path)
                    else ""
                ),
                "screenshotSizeBytes": (
                    os.path.getsize(step.screenshot_path)
                    if step.screenshot_path and os.path.isfile(step.screenshot_path)
                    else 0
                ),
            }
            for step in result.steps
        ],
        "artifacts": artifacts,
    }


def _durable(url: object) -> bool:
    return isinstance(url, str) and bool(url) and not url.startswith("file:")


def _unlink(path: str) -> None:
    if not path:
        return
    with suppress(OSError):
        Path(path).unlink(missing_ok=True)


def _unlink_matches(root: Path, pattern: str) -> None:
    for candidate in root.rglob(pattern):
        _unlink(str(candidate))


def _deepest_directories(root: Path) -> list[Path]:
    directories = [candidate for candidate in root.rglob("*") if candidate.is_dir()]
    directories.sort(key=lambda path: len(path.parts), reverse=True)
    return directories


def _remove_empty_directories(root: Path) -> None:
    for directory in _deepest_directories(root):
        with suppress(OSError):
            directory.rmdir()


def _cleanup_committed_result(result: TestResult, payload: dict[str, object], paths: Paths) -> None:
    """只丢弃 blob URL 与结果行都已持久化的证据。"""
    artifacts = payload.get("artifacts")
    video_path = result.video_path
    video_durable = False
    if isinstance(artifacts, list) and artifacts and isinstance(artifacts[0], dict):
        video_durable = _durable(artifacts[0].get("url"))
    if video_durable:
        _unlink(video_path)
        # 每个测试独占一个录像目录。删除它同时清掉被中断的/更早的运行
        # 遗留的陈旧 Playwright 录像。
        video_dir = Path(video_path).parent
        try:
            if video_dir.resolve().is_relative_to(paths.tmp_dir.resolve()):
                _unlink_matches(video_dir, "*.webm")
                _remove_empty_directories(video_dir)
                with suppress(OSError):
                    video_dir.rmdir()
        except OSError:
            pass

    # 每步 PNG 被刻意保留。``<TC>.result.json`` 旁车文件会一直
    # 指向它们，而之后每一次基于旁车文件的发布（黑盒
    # 兼容路径、未变更运行的重发布）都会从这些文件
    # 重新上传。删掉它们会让第二次发布送出没有证据的步骤，
    # 从而悄悄清空 Web 预览与 UAT PDF 的 Evidence 列。
    # 它们很小（几十 KB），下一次运行会覆盖同名文件。

    # 最终截图不发布，因为最后记录的步骤
    # 已经是预览。本结果提交之后即可安全丢弃。
    _unlink(result.screenshot_path)


def cleanup_transient_media(paths: Paths) -> None:
    """完全成功发布之后移除临时浏览器媒体。"""
    if not paths.tmp_dir.is_dir():
        return
    # PNG 保留：它们是之后基于旁车文件的发布要重新上传的证据。
    _unlink_matches(paths.tmp_dir, "*.webm")
    _unlink_matches(paths.tmp_dir, "*.zip")
    # 自底向上删除空目录；JSON/报告文件保持不动。
    _remove_empty_directories(paths.tmp_dir)


class PublishSession:
    """先建用例、逐测试发布，背后是一次持久的 Divine 运行。"""

    def __init__(
        self,
        config: Config,
        cases: list[PlanCase],
        paths: Paths,
        *,
        binding: BindingResult | None = None,
    ) -> None:
        self.config = config
        self.cases = cases
        self.paths = paths
        self.binding = binding
        self.client: DivineClient | None = None
        self.project_id = ""
        self.run_id = ""
        self.run_status = "RUNNING"
        self.created = 0
        self.reused = 0
        self.stale: list[object] = []
        self.appended = 0
        self.reason = ""

    def start(self) -> dict[str, object]:
        """在测试执行前 upsert 用例并创建 RUNNING 行。"""
        if not self.config.publish.enabled:
            self.reason = "publish disabled"
            return {"started": False, "reason": self.reason, "mode": "local_only"}
        if self.binding is not None and self.binding.blocks_publish:
            self.reason = self.binding.detail
            return {"started": False, "reason": self.reason, "blocked": True}
        if self.binding is None and not self.config.publish.project_id:
            self.reason = "publish.projectId not set"
            return {"started": False, "reason": self.reason}

        from divine_lifecycle.http_client import DivineClient
        from divine_lifecycle.retest import project_slug, rewrite_project_id

        by_slug = self.binding is not None and self.binding.status in (
            "first_setup",
            "recreate_requested",
        )
        bound_id = (
            ""
            if by_slug
            else (
                self.binding.project_id
                if self.binding is not None
                else self.config.publish.project_id
            )
        )
        slug = project_slug(self.config.project_name) if by_slug else ""
        api_url = self.config.publish.api_url or os.environ.get("DIVINE_API_URL", "")
        token = self.config.publish.token or os.environ.get("DIVINE_API_KEY") or None
        client = DivineClient(
            api_url,
            token=token,
            workspace_id=self.config.publish.workspace_id or None,
            timeout=180.0,
        )
        self.client = client
        client.__enter__()
        try:
            imported = client.bulk_import_cases(
                project_id=bound_id,
                project_slug=slug,
                project_name=self.config.project_name if by_slug else "",
                suite_name=_suite_name(self.config),
                mode=self.config.mode.value,
                cases=_case_payloads(self.cases, self.paths),
                mark_stale=bool(self.cases),
            )
            self.project_id = str(imported.get("projectId", "") or "") or bound_id
            rows = imported.get("imported", [])
            imported_rows = rows if isinstance(rows, list) else []
            self.created = sum(
                1 for row in imported_rows if isinstance(row, dict) and row.get("created")
            )
            self.reused = len(imported_rows) - self.created
            stale = imported.get("stale", [])
            self.stale = stale if isinstance(stale, list) else []
            started = client.ingest_run(
                project_id=self.project_id,
                suite_name=_suite_name(self.config),
                name=f"{self.config.project_name} lifecycle",
                results=[],
                finalize=False,
            )
            self.run_id = str(started.get("runId", "") or "")
            self.run_status = str(started.get("status", "RUNNING") or "RUNNING")
            if not self.run_id:
                raise RuntimeError("server did not return a runId")
        except Exception as exc:
            self.reason = f"connection error: {type(exc).__name__}: {exc}"
            self.close()
            return {"started": False, "reason": self.reason}

        if by_slug and self.project_id and self.project_id != self.config.publish.project_id:
            rewrite_project_id(self.config.config_path, self.project_id)
        return {
            "started": True,
            "projectId": self.project_id,
            "runId": self.run_id,
            "imported": self.created + self.reused,
            "created": self.created,
            "reused": self.reused,
            "stale": self.stale,
        }

    def append(self, result: TestResult, *, classification: str = "") -> bool:
        """上传 + 追加一个测试，然后释放已提交的暂存媒体。"""
        if self.client is None or not self.run_id or self.reason:
            return False
        payload = _result_payload(self.client, result, self.cases, classification)
        try:
            response = self.client.ingest_run(
                run_id=self.run_id,
                finalize=False,
                project_id=self.project_id,
                suite_name=_suite_name(self.config),
                name=f"{self.config.project_name} lifecycle",
                results=[payload],
            )
        except Exception as exc:
            # 保留本地暂存文件：结果行没有提交，因此这次发布
            # 即使 blob 上传碰巧完成也不持久。
            self.reason = f"incremental publish failed: {type(exc).__name__}: {exc}"
            return False
        self.run_status = str(response.get("status", "RUNNING") or "RUNNING")
        self.appended += 1
        _cleanup_committed_result(result, payload, self.paths)
        return True

    def finish(self, *, coverage: dict[str, object] | None = None) -> dict[str, object]:
        """最后一个结果之后收尾计数器/状态。"""
        if self.client is None or not self.run_id:
            return {"published": False, "reason": self.reason or "publish not started"}
        if self.reason:
            self.close()
            return {
                "published": False,
                "reason": self.reason,
                "projectId": self.project_id,
                "runId": self.run_id,
                "partial": self.appended,
            }
        try:
            coverage_payload = coverage
            coverage_file = self.config.testing.coverage_file
            coverage_path = Path(coverage_file)
            if coverage_file and not coverage_path.is_absolute():
                coverage_path = self.config.project_path / coverage_path
            if not coverage_file:
                coverage_path = self.paths.coverage_json
            if coverage_path.is_file():
                coverage_payload = {
                    **(coverage or {}),
                    "artifactUrl": self.client.upload_file(
                        str(coverage_path), content_type="application/json"
                    ),
                }
            run = self.client.ingest_run(
                run_id=self.run_id,
                finalize=True,
                project_id=self.project_id,
                suite_name=_suite_name(self.config),
                name=f"{self.config.project_name} lifecycle",
                results=[],
                coverage_summary=coverage_payload,
            )
            self.run_status = str(run.get("status", "") or "")
        except Exception as exc:
            self.reason = f"finalize publish failed: {type(exc).__name__}: {exc}"
            self.close()
            return {
                "published": False,
                "reason": self.reason,
                "projectId": self.project_id,
                "runId": self.run_id,
                "partial": self.appended,
            }
        self.close()
        cleanup_transient_media(self.paths)
        return {
            "published": True,
            "projectId": self.project_id,
            "runId": self.run_id,
            "runStatus": self.run_status,
            "imported": self.created + self.reused,
            "created": self.created,
            "reused": self.reused,
            "stale": self.stale,
        }

    def close(self) -> None:
        if self.client is not None:
            self.client.__exit__(None, None, None)
            self.client = None


def publish_results(
    config: Config,
    summary: RunSummary,
    cases: list[PlanCase],
    paths: Paths,
    *,
    binding: BindingResult | None = None,
    classifications: dict[str, str] | None = None,
) -> dict[str, object]:
    session = PublishSession(config, cases, paths, binding=binding)
    started = session.start()
    if not started.get("started"):
        return {
            "published": False,
            "reason": started.get("reason", "publish did not start"),
            **({"mode": started["mode"]} if "mode" in started else {}),
            **({"blocked": started["blocked"]} if "blocked" in started else {}),
        }
    kinds = classifications or {}
    for result in summary.results:
        if not session.append(result, classification=kinds.get(result.test_id, "")):
            break
    return session.finish(coverage=summary.coverage)


__all__ = ["PublishSession", "cleanup_transient_media", "publish_results"]
