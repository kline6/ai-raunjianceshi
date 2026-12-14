"""按 forge 的评论发布器。新增 forge = 一条 _FORGES 条目 + 一个 class。"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Protocol

from divine_lifecycle.ci_report import COMMENT_MARKER

# 顺序很重要：Gitea Actions 为兼容性也会设置 GITHUB_ACTIONS，
# 所以要先检查 gitea 标记。
_FORGES = [
    ("gitea", "GITEA_ACTIONS"),
    ("github", "GITHUB_ACTIONS"),
    ("gitlab", "GITLAB_CI"),
    ("bitbucket", "BITBUCKET_BUILD_NUMBER"),
]


def detect_forge() -> str | None:
    for forge, marker in _FORGES:
        if os.environ.get(marker):
            return forge
    return None


class CommentPublisher(Protocol):
    def publish(self, markdown: str) -> None:
        """在活动 PR/MR 上 upsert 带标记的评论。"""
        ...


class HttpClient(Protocol):
    def __call__(self, method: str, url: str, body: dict[str, object] | None = None) -> object: ...


def _default_http(token: str) -> HttpClient:
    def _request(method: str, url: str, body: dict[str, object] | None = None) -> object:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode() or "null")

    return _request


class GitHubPublisher:
    """upsert PR 评论。GitLab/Bitbucket/Gitea：结构相同，端点不同。"""

    def __init__(
        self,
        *,
        token: str,
        repo: str,
        pr_number: int,
        api_base: str = "https://api.github.com",
        http: HttpClient | None = None,
    ) -> None:
        self._base = f"{api_base}/repos/{repo}/issues/{pr_number}/comments"
        self._http = http or _default_http(token)
        self._api_base = api_base
        self._repo = repo

    def publish(self, markdown: str) -> None:
        response = self._http("GET", self._base)
        existing = response if isinstance(response, list) else []
        for comment in existing:
            if not isinstance(comment, dict):
                continue
            if COMMENT_MARKER in str(comment.get("body", "")):
                url = f"{self._api_base}/repos/{self._repo}/issues/comments/{comment.get('id')}"
                self._http("PATCH", url, {"body": markdown})
                return
        self._http("POST", self._base, {"body": markdown})

    @classmethod
    def from_env(cls) -> GitHubPublisher | None:
        token = os.environ.get("GITHUB_TOKEN", "")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        pr = _pr_number_from_env()
        if not (token and repo and pr):
            return None
        return cls(token=token, repo=repo, pr_number=pr)


def _pr_number_from_env() -> int | None:
    # refs/pull/42/merge -> 42 ；回退：事件载荷
    ref = os.environ.get("GITHUB_REF", "")
    parts = ref.split("/")
    if len(parts) >= 3 and parts[1] == "pull" and parts[2].isdigit():
        return int(parts[2])
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    if event_path and os.path.isfile(event_path):
        with open(event_path, encoding="utf-8") as f:
            payload = json.load(f)
        number = (payload.get("pull_request") or {}).get("number")
        if isinstance(number, int):
            return number
    return None


def make_publisher() -> CommentPublisher | None:
    """工厂：按检测到的 forge 返回对应 publisher；新增 forge 时在此添加分支。"""
    forge = detect_forge()
    if forge == "github":
        return GitHubPublisher.from_env()
    return None  # gitlab/bitbucket/gitea：后续再做，每个 forge 一个 class
