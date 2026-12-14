"""原生 ARQ 入口。短时 Redis 故障只重试轮询而不重启执行器。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import structlog
from arq.worker import Worker, get_kwargs
from redis.exceptions import AuthenticationError, AuthorizationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from divine_runner.worker import WorkerSettings

if TYPE_CHECKING:
    from arq.typing import WorkerSettingsBase

log = structlog.get_logger(__name__)
# 等待合计 55.5 秒。超出预算让进程明确失败并交给服务管理器处理。
_POLL_BACKOFF = (0.5, 1.0, 2.0, 4.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0)


class _QueueWorker(Worker):
    """保留原 ARQ 实例、运行中的任务和租约。不重发业务请求或重新入队。"""

    _broker_down = False

    async def _poll_iteration(self) -> None:
        # ARQ 的主循环没有独立的轮询错误钩子。重跑 main/startup 会将仍在
        # 处理的 RUNNING 行误判为上个进程遗留的任务。因此只恢复当前轮询。
        delays = iter(_POLL_BACKOFF)
        while True:
            try:
                await super()._poll_iteration()
            except (AuthenticationError, AuthorizationError):
                raise
            except (RedisConnectionError, RedisTimeoutError) as exc:
                # ARQ 在占用并发名额后才申请任务租约。尚未建立对应的
                # asyncio 任务时不能重复申请状态未明的租约。
                active = sum(not task.done() for task in self.tasks.values())
                if not self.allow_pick_jobs or self.job_counter > active:
                    raise
                self._broker_down = True
                delay = next(delays, None)
                if delay is None:
                    raise
                log.warning("runner.queue.retry", delay=delay, error=type(exc).__name__)
                await asyncio.sleep(delay)
            else:
                if self._broker_down:
                    log.info("runner.queue.reconnected")
                self._broker_down = False
                return

    async def close(self) -> None:
        if not self._broker_down or self._pool is None:
            await super().close()
            return
        # ARQ 默认先删除心跳再调用关闭钩子。断线等待期间收到取消后
        # 心跳删除失败也必须释放数据库、MCP 和 Redis 资源。
        try:
            await asyncio.gather(*self.tasks.values())
            try:
                await self.pool.delete(self.health_check_key)
            except (RedisConnectionError, RedisTimeoutError):
                log.warning("runner.queue.health_expiry_pending")
        finally:
            try:
                if self.on_shutdown:
                    await self.on_shutdown(self.ctx)
            finally:
                await self.pool.aclose(close_connection_pool=True)
                self._pool = None


def main() -> None:
    """沿用 ARQ 对 WorkerSettings 的解析与信号处理。"""
    settings = cast("type[WorkerSettingsBase]", WorkerSettings)
    # ARQ 的 get_kwargs 将混合配置误标为 dict[str, NameError]。
    _QueueWorker(**get_kwargs(settings)).run()  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
