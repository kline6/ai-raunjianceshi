"""``scripts/export-openapi.py`` 的测试用例。

导出脚本是 CI 疏远门禁的核心（参见 ``.github/workflows/ci.yml``）。这些测试固定了两个不变量：

1. 运行该脚本会在选定路径写入一个可解析的 OpenAPI 文档。
2. 两次连续运行会产生字节级别的相同输出（sort_keys 稳定性），因此 CI 中任何可观察到的差异都意味着实际的接口变更。

我们将脚本作为模块导入，而不是启动子进程，这样可以使用 mypy 对测试进行类型检查，并且进程中的 FastAPI 应用可以在两个断言中复用（这样更便宜且避免了 ``uv run`` 的冷启动开销）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT_PATH = _REPO_ROOT / "scripts" / "export-openapi.py"


def _load_export_module() -> ModuleType:
    """Import `scripts/export-openapi.py` 使用一个合成的模块名称。

    文件名中的连字符使得普通的 `import` 不可能；importlib 的 spec-from-file-location 是标准的解决方法。
    """
    spec = importlib.util.spec_from_file_location("divine_export_openapi", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_openapi_export_writes_file(tmp_path: Path) -> None:
    """测试 PlaywrightConfig 模式序列化和别名解析。"""
    export = _load_export_module()
    output = tmp_path / "openapi.json"

    exit_code = export.main([str(output)])

    assert exit_code == 0
    assert output.exists()
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["openapi"].startswith("3.")
    assert payload["info"]["title"] == "Divine API"
    # 从 scripts/export-openapi.py 导入一个合成模块名称。 文件名中的破折号使得普通的 ``import`` 不可能；importlib 的 spec-from-file-location 是标准的解决方案。
    assert "/health" in payload["paths"]
    assert len(payload["paths"]) > 1


def test_openapi_export_stable(tmp_path: Path) -> None:
    """连续两次导出会产生字节上完全相同的文件（sort_keys 稳定性）."""
    export = _load_export_module()
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"

    assert export.main([str(first)]) == 0
    assert export.main([str(second)]) == 0

    assert first.read_bytes() == second.read_bytes()
