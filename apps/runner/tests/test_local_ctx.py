import pytest
from divine_runner.local_ctx import build_local_ctx


@pytest.mark.asyncio
async def test_build_local_ctx_has_required_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    # 封闭式：即使 .env 导出了 URL，也绝不碰真实 Postgres。
    monkeypatch.setenv("DIVINE_RUNNER_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("DIVINE_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    ctx: dict[str, object] = {}
    await build_local_ctx(ctx)
    try:
        for key in ("settings", "engine", "session_factory", "redis", "invoker", "registry"):
            assert key in ctx, f"missing ctx key: {key}"
        # local 模式从不接 ARQ 版缺陷自动归集器
        assert ctx.get("defect_auto_filer") is None
    finally:
        engine = ctx.get("engine")
        if engine is not None:
            await engine.dispose()  # type: ignore[attr-defined]
