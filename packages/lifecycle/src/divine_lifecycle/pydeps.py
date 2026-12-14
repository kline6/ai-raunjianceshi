"""为生成的测试所依赖的包做按需 pip 安装。

Divine 自己负责测试运行时：测应用的人只管跑自己的应用，而不做
``pip install``。生成的后端测试导入 ``requests``，前端测试驱动
``playwright``，因此两者都装进真正执行它们的解释器 —— 也就是运行本模块的
同一个解释器，因为 ``runner.run_tests`` 会 shell 出去用 ``sys.executable``。
包本来就能导入时，这里的一切都是幂等且开销极小的。
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import site
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class DepStatus:
    ready: bool
    detail: str


def importable(module: str) -> bool:
    try:
        importlib.import_module(module)
    except ImportError:
        return False
    return True


def pip_install_variants(pkg: str) -> list[list[str]]:
    """按顺序尝试的 pip 参数变体，随解释器情况调整。

    - 在 venv 内（``sys.prefix != sys.base_prefix``）：装进 venv 的
      site —— 不用 ``--user``（venv 内不允许），也不必对付 PEP-668 标记。
    - 系统/Homebrew/发行版解释器：优先 ``--user``（限定在用户 site 内，
      本解释器与执行生成测试的子进程都能导入），并用
      ``--break-system-packages`` 兜底 PEP-668 的“externally-managed”
      环境（Homebrew、Debian）。
    """
    base = [sys.executable, "-m", "pip", "install", "--upgrade", pkg]
    in_venv = sys.prefix != sys.base_prefix
    if in_venv:
        return [base]
    return [[*base, "--user"], [*base, "--user", "--break-system-packages"]]


def ensure_pip() -> None:
    """尽力而为：解释器缺 pip 时用 ensurepip 引导安装
    （精简 venv / 裁剪过的 python 可能不带 pip）。"""
    if importlib.util.find_spec("pip") is not None:
        return
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        subprocess.run(
            [sys.executable, "-m", "ensurepip", "--upgrade"],
            capture_output=True,
            text=True,
            timeout=180,
        )


def make_importable_in_process() -> None:
    """不重启就让刚装好的包对正在运行的解释器可见。在用户 site 目录
    出现之前启动的服务器，其 ``sys.path`` 里从来没有该路径（``site`` 只在
    启动时添加用户 site，且仅当它已存在）—— 现在补上并清掉导入缓存。"""
    usersite = site.getusersitepackages()
    if isinstance(usersite, str):
        site.addsitedir(usersite)
    importlib.invalidate_caches()


def install(pkg: str, module: str, timeout_sec: int) -> DepStatus:
    """安装 ``pkg`` 并报告 ``module`` 是否变得可导入。"""
    ensure_pip()
    detail = "pip unavailable"
    for argv in pip_install_variants(pkg):
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_sec)
        except (subprocess.TimeoutExpired, OSError) as exc:
            detail = str(exc)
            continue
        if proc.returncode == 0:
            make_importable_in_process()
            if importable(module):
                return DepStatus(True, f"{pkg} installed on demand")
            detail = f"pip reported success but {module} is still not importable"
            continue
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        detail = " | ".join(tail) if tail else f"pip exited {proc.returncode}"
    return DepStatus(
        False,
        f"could not auto-install {pkg} (interpreter: {sys.executable}): {detail}. "
        f"Install it manually: '{sys.executable} -m pip install {pkg}'",
    )


def ensure(
    pkg: str, module: str | None = None, *, auto_install: bool = True, timeout_sec: int = 300
) -> DepStatus:
    """让 ``module`` 可导入，必要时按需安装 ``pkg``。"""
    module = module or pkg
    if importable(module):
        return DepStatus(True, "ready")
    if not auto_install:
        return DepStatus(False, f"{pkg} not installed (auto-install disabled)")
    return install(pkg, module, timeout_sec)


_VENV_BIN = ("bin/python", "Scripts/python.exe")
_PROJECT_VENV_DIRS = (".venv", "venv", ".venv-divine", "env")


def project_interpreter(project_path: Path) -> str | None:
    """被测项目自带的解释器（如果它提供了的话）。

    项目自己的测试会导入项目自己的依赖，而 Divine 的解释器对此一无所知。
    优先用仓库里的 venv —— 这相当于 ``npm exec`` 对 Node 适配器已经在做的事。
    """
    for name in _PROJECT_VENV_DIRS:
        for rel in _VENV_BIN:
            candidate = project_path / name / rel
            if candidate.is_file():
                return str(candidate)
    return None


__all__ = [
    "DepStatus",
    "ensure",
    "ensure_pip",
    "importable",
    "install",
    "make_importable_in_process",
    "pip_install_variants",
    "project_interpreter",
]
