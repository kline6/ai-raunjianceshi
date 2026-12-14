import pytest
from divine_runner import local_supervisor


@pytest.mark.asyncio
async def test_drain_once_runs_each_queued_run(monkeypatch: pytest.MonkeyPatch) -> None:
    executed: list[str] = []

    async def fake_run_test_case(ctx: dict[str, object], run_id: str) -> dict[str, object]:
        executed.append(run_id)
        return {"ok": True}

    async def fake_next_queued(session_factory: object) -> list[str]:
        return ["run-a", "run-b"]

    monkeypatch.setattr(local_supervisor, "run_test_case", fake_run_test_case)
    monkeypatch.setattr(local_supervisor, "_next_queued_run_ids", fake_next_queued)

    ctx = {"session_factory": object()}
    await local_supervisor.drain_once(ctx)

    assert executed == ["run-a", "run-b"]


@pytest.mark.asyncio
async def test_drain_once_poll_error_does_not_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    """_next_queued_run_ids 抛异常不得让循环崩溃。"""

    async def fake_next_queued(session_factory: object) -> list[str]:
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(local_supervisor, "_next_queued_run_ids", fake_next_queued)

    ctx = {"session_factory": object()}
    # 不得抛出
    await local_supervisor.drain_once(ctx)


@pytest.mark.asyncio
async def test_drain_once_run_error_continues_remaining(monkeypatch: pytest.MonkeyPatch) -> None:
    """某个 run_id 的 run_test_case 抛异常不得阻塞后面的 run_id。"""
    executed: list[str] = []

    async def fake_run_test_case(ctx: dict[str, object], run_id: str) -> dict[str, object]:
        if run_id == "run-a":
            raise RuntimeError("runner exploded")
        executed.append(run_id)
        return {"ok": True}

    async def fake_next_queued(session_factory: object) -> list[str]:
        return ["run-a", "run-b"]

    monkeypatch.setattr(local_supervisor, "run_test_case", fake_run_test_case)
    monkeypatch.setattr(local_supervisor, "_next_queued_run_ids", fake_next_queued)

    ctx = {"session_factory": object()}
    await local_supervisor.drain_once(ctx)

    assert executed == ["run-b"]


def test_supervisor_lock_mutual_exclusion(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    assert isinstance(tmp_path, Path)
    monkeypatch.chdir(tmp_path)
    lock1 = local_supervisor._acquire_supervisor_lock()
    assert lock1 is not None

    # lock1 被占用时的第二次尝试应返回 None
    lock2 = local_supervisor._acquire_supervisor_lock()
    assert lock2 is None

    # 关掉 lock1 之后, 锁应能再次获取
    lock1.close()
    lock3 = local_supervisor._acquire_supervisor_lock()
    assert lock3 is not None
    lock3.close()


@pytest.mark.asyncio
async def test_reconcile_zombie_runs() -> None:
    from unittest.mock import AsyncMock, MagicMock

    from divine_shared.domain.enums import RunStatus

    zombie = MagicMock()
    zombie.id = "run-zombie"
    zombie.status = RunStatus.RUNNING
    zombie.metadata_json = {}

    session = AsyncMock()
    session.execute.return_value = MagicMock(
        scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[zombie])))
    )

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session

    await local_supervisor._reconcile_zombie_runs(factory)

    assert zombie.status == RunStatus.INTERRUPTED
    assert (
        zombie.metadata_json["reconciliation"] == "Supervisor restarted while run was in progress"
    )
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_ready_marker_after_supervisor_initialization(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from pathlib import Path
    from unittest.mock import AsyncMock

    assert isinstance(tmp_path, Path)
    token = "a" * 32
    marker = tmp_path / f"supervisor-{token}.ready"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DIVINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DIVINE_SUPERVISOR_READY_TOKEN", token)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

    async def prepare(ctx: dict[str, object]) -> None:
        assert not marker.exists()
        ctx["session_factory"] = object()

    async def first_poll(ctx: dict[str, object]) -> None:
        assert marker.is_file()
        raise asyncio.CancelledError

    monkeypatch.setattr(local_supervisor, "build_local_ctx", prepare)
    monkeypatch.setattr(local_supervisor, "_reconcile_zombie_runs", AsyncMock())
    monkeypatch.setattr(local_supervisor, "drain_once", first_poll)
    with pytest.raises(asyncio.CancelledError):
        await local_supervisor.serve()
