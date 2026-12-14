"""测试运行时共享的按需 pip 供给的单元测试。

密闭：不真跑 pip。我们断言 argv 选择逻辑（关键路径：
venv 还是系统，PEP-668 回退），以及模块已可导入时
``ensure`` 会跳过工作。

"""

from __future__ import annotations

from divine_lifecycle import pydeps


def test_pip_variants_in_venv_installs_into_venv(monkeypatch) -> None:
    # venv => prefix 与 base_prefix 不同；不加 --user，不与 PEP-668 纠缠。
    monkeypatch.setattr(pydeps.sys, "prefix", "/tmp/venv")
    monkeypatch.setattr(pydeps.sys, "base_prefix", "/usr")
    variants = pydeps.pip_install_variants("playwright")
    assert len(variants) == 1
    assert "--user" not in variants[0]
    assert "--break-system-packages" not in variants[0]
    assert variants[0][-1] == "playwright"


def test_pip_variants_system_has_user_then_break_system(monkeypatch) -> None:
    # 非 venv => 先 --user，再为 PEP-668 加 --break-system-packages。
    monkeypatch.setattr(pydeps.sys, "prefix", "/usr")
    monkeypatch.setattr(pydeps.sys, "base_prefix", "/usr")
    variants = pydeps.pip_install_variants("requests")
    assert len(variants) == 2
    assert "--user" in variants[0] and "--break-system-packages" not in variants[0]
    assert "--user" in variants[1] and "--break-system-packages" in variants[1]


def test_ensure_is_a_noop_when_already_importable(monkeypatch) -> None:
    installs: list[str] = []
    monkeypatch.setattr(pydeps, "install", lambda pkg, *_: installs.append(pkg))
    status = pydeps.ensure("json", "json")
    assert status.ready is True
    assert installs == []  # 已可导入 => 绝不调起 pip


def test_ensure_without_autoinstall_reports_the_missing_package(monkeypatch) -> None:
    monkeypatch.setattr(pydeps, "importable", lambda _: False)
    status = pydeps.ensure("requests", auto_install=False)
    assert status.ready is False
    assert "requests" in status.detail


def test_ensure_install_failure_names_the_manual_command(monkeypatch) -> None:
    monkeypatch.setattr(pydeps, "importable", lambda _: False)
    monkeypatch.setattr(pydeps, "ensure_pip", lambda: None)
    monkeypatch.setattr(pydeps, "pip_install_variants", lambda _: [])
    status = pydeps.ensure("requests")
    assert status.ready is False
    assert "-m pip install requests" in status.detail


def test_project_interpreter_prefers_the_repo_venv(tmp_path) -> None:
    venv_python = tmp_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("")
    assert pydeps.project_interpreter(tmp_path) == str(venv_python)


def test_project_interpreter_is_none_without_a_venv(tmp_path) -> None:
    assert pydeps.project_interpreter(tmp_path) is None


if __name__ == "__main__":
    import pytest

    raise SystemExit(pytest.main([__file__, "-q"]))
