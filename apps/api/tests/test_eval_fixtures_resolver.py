"""eval fixtures 目录解析的单元测试（无数据库，无测试框架）。

修复打包部署的 400 错误 — uvicorn 以任意当前工作目录运行，所以旧的 cwd 相对的 ``eval/fixtures`` 默认路径会抛出“未找到 fixtures 目录”的错误。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from divine_api.routers.eval_runs import _fixtures_dir


def test_env_override_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DIVINE_EVAL_FIXTURES_DIR", str(tmp_path))
    assert _fixtures_dir() == tmp_path


def test_resolves_cwd_relative(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DIVINE_EVAL_FIXTURES_DIR", raising=False)
    (tmp_path / "eval" / "fixtures").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    assert _fixtures_dir() == (tmp_path / "eval" / "fixtures").resolve()


def test_resolves_repo_checkout_when_cwd_has_none(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 当前工作目录下没有 eval/fixtures — 仍然需要通过 __file__ 的上层目录解析
    # （此代码库检出包含在根目录下的 apps/api，该根目录有 eval/fixtures）。
    monkeypatch.delenv("DIVINE_EVAL_FIXTURES_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    resolved = _fixtures_dir()
    assert resolved.is_dir()
    assert resolved.name == "fixtures"
