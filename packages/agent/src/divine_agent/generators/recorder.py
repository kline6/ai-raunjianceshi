"""实时浏览器录制会话管理器（M2 Task 4）。

纯确定性的「事件→步骤」映射，不用 LLM —— 在每个层级都运行。管理器
掌管 :class:`~divine_db.models.recorder_session.RecorderSession` 的生命周期：

* :meth:`start` —— 创建该行（``status=active``、``ws_room=recorder:<id>``、
  TTL = ``now + ttl_minutes``），并 *尽力* 请求 ``playwright-mcp`` 开始
  录制。内置服务商声明了 ``browser.start_recording`` /
  ``browser.stop_recording``（见 :mod:`divine_mcp.bundled.playwright`` 的
  ``DECLARED_TOOLS``），但执行器从未驱动过它们，因此我们把这个调用
  当作建议性的：失败（工具缺失 / 未实现）会被吞掉，
  会话仍通过 :meth:`append_event` 接收客户端推送的事件来完成录制。
* :meth:`append_event` —— 把一个 :class:`RecorderEvent` 持久化到
  ``captured_events_json``，并发布到 Redis 的 ``recorder:<id>`` 频道，
  供 WS 网关分发给在线订阅者。
* :meth:`finalize` —— 尽力调用 ``browser.stop_recording``（它返回的 trace
  若有则合并），然后把捕获的事件转换成一份 DRAFT
  :class:`TestCaseDraft`（``source=RECORDER``），并把会话标记为已定稿。
* :meth:`expire_idle_sessions` —— 清扫超过 TTL 的 ``active`` 会话，停止
  录制，并把它们标记为 ``expired``（由 API 定时驱动）。

转换规则（:meth:`_convert_events_to_case`）：

* ``navigate`` / ``click`` / ``type`` / ``assert`` 事件各生成一个步骤。
* 标记 ``masked=True``（密码字段）的 ``type`` 事件，其值渲染为
  ``{{password}}`` 占位符 —— 原始密钥永不会进入用例。
* ``status`` 为 4xx/5xx 的 ``network`` 事件会变成一条自动断言步骤
  （``assert response.status == <observed>``）。
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from divine_shared.domain.enums import CaseSource, Priority, TargetKind
from divine_shared.schemas.generator_input import (
    RecorderEvent,
    RecorderEventKind,
    RecorderFinalizeRequest,
    RecorderSessionStartRequest,
    TestCaseDraft,
    TestStepDraft,
)

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from redis.asyncio import Redis as AsyncRedis
    from divine_db.models.recorder_session import RecorderSession
    from divine_db.repositories.recorder_sessions import RecorderSessionRepo
    from divine_mcp.invoker import McpInvoker

#: 每个录制步骤路由到的服务商（playwright-mcp，FE_WEB）。
_PROVIDER = "playwright-mcp"

#: 替换被遮蔽（敏感）``type`` 值的占位符。
_PASSWORD_PLACEHOLDER = "{{password}}"


class RecorderSessionNotFound(Exception):
    """没有活跃会话匹配该 id（或它属于别的工作区）。

    路由层把它映射为 ``404``（绝不用 403），使调用方无法探测
    其他工作区里会话是否存在。
    """

    def __init__(self, session_id: str) -> None:
        super().__init__(f"recorder session {session_id} not found")
        self.session_id = session_id


class RecorderSessionExpired(Exception):
    """会话不再是 ``active``（已过期、已定稿或已取消）。

    路由层把它映射为 ``410 Gone`` —— 资源曾经存在但其窗口
    已关闭，因此该操作永久不可用。
    """

    def __init__(self, session_id: str, status: str) -> None:
        super().__init__(f"recorder session {session_id} is {status}, not active")
        self.session_id = session_id
        self.status = status


class RecorderSessionManager:
    """编排单个工作区的录制会话。每个请求一个实例。"""

    def __init__(
        self,
        mcp_invoker: McpInvoker,
        recorder_repo: RecorderSessionRepo,
        redis: AsyncRedis | object | None = None,
        ttl_minutes: int = 30,
        api_base_url: str = "",
    ) -> None:
        self._mcp = mcp_invoker
        self._repo = recorder_repo
        self._redis = redis
        self._ttl = timedelta(minutes=ttl_minutes)
        self._api_base_url = api_base_url

    # ------------------------------------------------------------------

    async def start(
        self,
        workspace_id: str,
        user_id: str | None,
        request: RecorderSessionStartRequest,
    ) -> tuple[RecorderSession, str | None]:
        """创建会话行，并尽力开始录制。

        返回持久化后的会话，外加可选的 ``browser_url``（服务商可能
        给出的 DevTools 预览链接）。``ws_room`` 由新分配的 id 推导，
        因此我们先创建该行（带一个占位值），在 flush 之前
        再打上规范的 ``recorder:<id>`` 房间名。
        """
        from divine_db.repositories.recorder_sessions import RecorderSessionCreate

        from divine_agent.generators.browser_launcher import (
            is_display_available,
            launch_headed_browser,
        )

        expires_at = datetime.now(tz=UTC) + self._ttl
        row = await self._repo.create(
            RecorderSessionCreate(
                workspace_id=workspace_id,
                user_id=user_id,
                project_id=request.project_id,
                start_url=request.start_url,
                mcp_provider=request.mcp_provider,
                ws_room="recorder:pending",
                expires_at=expires_at,
            )
        )
        row.ws_room = f"recorder:{row.id}"
        if hasattr(self._repo, "session") and hasattr(self._repo.session, "commit"):
            await self._repo.session.commit()

        # 若请求了原生有头模式，或处于桌面环境，则拉起一个真实浏览器窗口
        should_headed = (
            request.mcp_provider in ("playwright-headed", "headed", "playwright-mcp", "")
            and is_display_available()
        )
        if should_headed:
            api_url = self._api_base_url or "http://localhost:8000/api/v1"
            spawned = await launch_headed_browser(
                session_id=row.id,
                start_url=request.start_url,
                api_url=api_url,
                workspace_id=workspace_id,
            )
            if spawned:
                log.info("Launched native headed browser session for %s", row.id)

        browser_url = await self._begin_recording(workspace_id, user_id, row.id, request)
        return row, browser_url

    async def _begin_recording(
        self,
        workspace_id: str,
        user_id: str | None,
        session_id: str,
        request: RecorderSessionStartRequest,
    ) -> str | None:
        """建议性的 ``browser.start_recording`` —— 容忍未实现的工具。

        内置服务商列出了该工具，但目前并未实现，因此任何失败
        都只记日志并忽略：录制改由客户端推送的
        事件完成。存在时返回服务商上报的 ``browser_url``。
        """
        from divine_mcp.invoker import InvokeContext

        ctx = InvokeContext(
            workspace_id=workspace_id,
            target_kind=TargetKind.FE_WEB,
            actor_user_id=user_id,
        )
        try:
            result = await self._mcp.invoke(
                explicit_provider=request.mcp_provider,
                tool="browser.start_recording",
                arguments={"session_id": session_id, "start_url": request.start_url},
                ctx=ctx,
            )
        except Exception as exc:
            log.warning("Advisory browser.start_recording failed (tolerated): %s", exc)
            return None
        browser_url = result.output.get("browser_url")
        return browser_url if isinstance(browser_url, str) else None

    # ------------------------------------------------------------------

    async def append_event(
        self, session_id: str, workspace_id: str, event: RecorderEvent
    ) -> RecorderSession | None:
        """持久化一个捕获的事件，并把它发布到 WS 房间。

        遇到未知 / 跨工作区的 id 抛 :class:`RecorderSessionNotFound`；
        会话不是 ``active`` 时抛 :class:`RecorderSessionExpired`。
        """
        session = await self._repo.get_by_id(session_id, workspace_id=workspace_id)
        if session is None:
            raise RecorderSessionNotFound(session_id)
        if session.status != "active":
            raise RecorderSessionExpired(session_id, session.status)

        if event.kind is RecorderEventKind.UPLOAD and isinstance(event.data, dict):
            from divine_agent.generators.browser_launcher import _save_upload_fixture

            _save_upload_fixture(event.data, workspace_id)

        payload = event.model_dump(mode="json")
        updated = await self._repo.append_event(session_id, payload, workspace_id=workspace_id)
        await self._publish(session.ws_room, payload)
        return updated

    async def _publish(self, ws_room: str, event: dict[str, Any]) -> None:
        """在 ``recorder:<id>`` 频道上发布一个事件，供 WS 分发。

        使用 WS 管理器 ``_build_envelope`` 所期望的
        ``{"event": ..., "data": ...}`` 信封，使客户端收到
        ``{"type": "event", "event": "generator.recorder.step", ...}`` 帧。
        """
        if self._redis is None or not hasattr(self._redis, "publish"):
            return
        message = json.dumps({"event": "generator.recorder.step", "data": event}, default=str)
        with contextlib.suppress(Exception):
            await self._redis.publish(ws_room, message)

    async def sync_events(
        self, session_id: str, workspace_id: str, events: list[dict[str, Any]]
    ) -> RecorderSession:
        """用清洗/编辑后的事件列表替换会话已捕获的事件。"""
        session = await self._repo.get_by_id(session_id, workspace_id=workspace_id)
        if session is None:
            raise RecorderSessionNotFound(session_id)
        if session.status != "active":
            raise RecorderSessionExpired(session_id, session.status)
        await self._repo.set_events(session_id, events, workspace_id=workspace_id)
        return session

    # ------------------------------------------------------------------

    async def finalize(
        self,
        session_id: str,
        workspace_id: str,
        user_id: str | None,
        request: RecorderFinalizeRequest,
    ) -> tuple[RecorderSession, TestCaseDraft]:
        """停止录制，并把捕获的日志转换成一份 DRAFT 用例。

        抛出的异常与 :meth:`append_event` 相同：
        :class:`RecorderSessionNotFound` / :class:`RecorderSessionExpired`。这里不会把会话标记为已定稿 ——
        调用方先持久化产出的 :class:`TestCaseDraft`，再带着新用例 id
        调 :meth:`mark_finalized`，这样外键才能满足。
        """
        session = await self._repo.get_by_id(session_id, workspace_id=workspace_id)
        if session is None:
            raise RecorderSessionNotFound(session_id)
        if session.status != "active":
            raise RecorderSessionExpired(session_id, session.status)

        from divine_agent.generators.browser_launcher import close_headed_browser

        await close_headed_browser(session_id, cleanup_storage=True)
        if request.events is not None:
            events = request.events
        else:
            trace_events = await self._stop_recording(
                workspace_id, user_id, session_id, session.mcp_provider
            )
            events = [*session.captured_events_json, *trace_events]

        for ev in events or []:
            if isinstance(ev, dict) and ev.get("kind") == "upload":
                ev_data = ev.get("data")
                if isinstance(ev_data, dict):
                    from divine_agent.generators.browser_launcher import _save_upload_fixture

                    _save_upload_fixture(ev_data, workspace_id)

        draft = self._convert_events_to_case(events, session.start_url, session_id, request)
        return session, draft

    async def resume(
        self,
        session_id: str,
        workspace_id: str,
        user_id: str | None = None,
    ) -> tuple[RecorderSession, str | None]:
        """通过在上次访问的 URL 上重新拉起浏览器，恢复一个活跃会话。"""
        from urllib.parse import quote

        session = await self._repo.get_by_id(session_id, workspace_id=workspace_id)
        if session is None:
            raise RecorderSessionNotFound(session_id)
        if session.status == "cancelled":
            updated = await self._repo.update_status(
                session_id, "active", workspace_id=workspace_id
            )
            if updated is not None:
                session = updated
        elif session.status != "active":
            raise RecorderSessionExpired(session_id, session.status)

        from divine_agent.generators.browser_launcher import (
            is_display_available,
            launch_headed_browser,
        )

        last_url = session.start_url
        for evt in reversed(session.captured_events_json or []):
            if not isinstance(evt, dict):
                continue
            if evt.get("frame_selector") or evt.get("frameSelector"):
                continue
            evt_url = evt.get("url")
            if evt_url and not str(evt_url).startswith("about:"):
                last_url = str(evt_url)
                break

        if is_display_available():
            api_url = self._api_base_url or "http://localhost:8000/api/v1"
            await launch_headed_browser(
                session_id=session.id,
                start_url=last_url,
                api_url=api_url,
                workspace_id=workspace_id,
            )

        encoded_url = quote(last_url, safe="")
        browser_url = f"/api/v1/generators/recorder/sessions/{session.id}/browse?url={encoded_url}&workspaceId={workspace_id}"
        return session, browser_url

    async def mark_finalized(self, session_id: str, workspace_id: str, case_id: str) -> None:
        """把会话转为 ``finalized``，并写入产出的用例 id。"""
        await self._repo.mark_finalized(
            session_id,
            finalized_case_id=case_id,
            finalized_at=datetime.now(tz=UTC),
            workspace_id=workspace_id,
        )

    async def cancel(self, session_id: str, workspace_id: str) -> RecorderSession:
        """把活跃会话标记为 ``cancelled``（尽力停止录制）。"""
        session = await self._repo.get_by_id(session_id, workspace_id=workspace_id)
        if session is None:
            raise RecorderSessionNotFound(session_id)
        if session.status != "active":
            raise RecorderSessionExpired(session_id, session.status)
        from divine_agent.generators.browser_launcher import close_headed_browser

        await close_headed_browser(session_id, cleanup_storage=True)
        await self._stop_recording(workspace_id, None, session_id, session.mcp_provider)
        updated = await self._repo.update_status(session_id, "cancelled", workspace_id=workspace_id)
        return updated if updated is not None else session

    async def _stop_recording(
        self,
        workspace_id: str,
        user_id: str | None,
        session_id: str,
        provider: str,
    ) -> list[dict[str, Any]]:
        """建议性的 ``browser.stop_recording`` —— 返回它给出的 trace 事件。

        容忍未实现的工具（返回 ``[]``）。若服务商确实
        返回了 trace，其 ``events`` 列表（已是 :class:`RecorderEvent`
        形状）会在定稿时与客户端推送的日志合并。
        """
        from divine_mcp.invoker import InvokeContext

        ctx = InvokeContext(
            workspace_id=workspace_id,
            target_kind=TargetKind.FE_WEB,
            actor_user_id=user_id,
        )
        try:
            result = await self._mcp.invoke(
                explicit_provider=provider,
                tool="browser.stop_recording",
                arguments={"session_id": session_id},
                ctx=ctx,
            )
        except Exception as exc:
            log.warning("Advisory browser.stop_recording failed (tolerated): %s", exc)
            return []
        events = result.output.get("events")
        if not isinstance(events, list):
            return []
        return [e for e in events if isinstance(e, dict)]

    # ------------------------------------------------------------------

    async def expire_idle_sessions(self) -> int:
        """停止并过期所有超过 TTL 的 ``active`` 会话。返回数量。"""
        now = datetime.now(tz=UTC)
        stale = await self._repo.list_active_expired(now)
        from divine_agent.generators.browser_launcher import close_headed_browser

        for session in stale:
            await close_headed_browser(session.id)
            await self._stop_recording(session.workspace_id, None, session.id, session.mcp_provider)
            await self._repo.update_status(session.id, "expired", workspace_id=session.workspace_id)
        return len(stale)

    # ------------------------------------------------------------------

    def _convert_events_to_case(
        self,
        events: Iterable[dict[str, Any]],
        start_url: str,
        session_id: str,
        request: RecorderFinalizeRequest,
    ) -> TestCaseDraft:
        """把捕获的事件映射为一份 DRAFT :class:`TestCaseDraft`（每个事件一个步骤）。"""
        coalesced_events: list[dict[str, Any]] = []
        for raw in events:
            if not isinstance(raw, dict):
                continue
            kind = raw.get("kind")
            text = str(raw.get("text") or "")
            # 过滤浏览器文件输入产生的多余 fakepath 输入事件
            if kind == "type" and (
                "fakepath" in text.lower() or text.startswith(("C:\\fakepath\\", "fakepath/"))
            ):
                continue
            if not coalesced_events:
                coalesced_events.append(raw)
                continue
            prev = coalesced_events[-1]
            # 合并同一选择器上连续的 type 事件（输入防抖产生的中间态）
            if (
                prev.get("kind") == "type"
                and raw.get("kind") == "type"
                and prev.get("selector") == raw.get("selector")
            ):
                coalesced_events[-1] = raw
                continue
            # 若 upload 事件紧跟在同一选择器的 type 事件之后（例如来自文件对话框），替换掉它
            if (
                prev.get("kind") == "type"
                and raw.get("kind") == "upload"
                and prev.get("selector") == raw.get("selector")
            ):
                coalesced_events[-1] = raw
                continue
            # 若 type 事件紧跟在同一选择器的 upload 事件之后，丢弃它
            if (
                prev.get("kind") == "upload"
                and raw.get("kind") == "type"
                and prev.get("selector") == raw.get("selector")
            ):
                continue
            # 把输入框上紧邻输入动作的 click 合并进同一选择器
            if (
                prev.get("kind") == "click"
                and raw.get("kind") == "type"
                and prev.get("selector") == raw.get("selector")
            ):
                coalesced_events[-1] = raw
                continue
            # 合并同一选择器上连续的 select 事件
            if (
                prev.get("kind") == "select"
                and raw.get("kind") == "select"
                and prev.get("selector") == raw.get("selector")
            ):
                coalesced_events[-1] = raw
                continue
            # 丢弃紧跟在链接/按钮 click 之后的多余 navigate 事件
            if prev.get("kind") == "click" and raw.get("kind") == "navigate":
                continue
            coalesced_events.append(raw)

        steps: list[TestStepDraft] = []
        order = 1
        for raw in coalesced_events:
            step = self._event_to_step(raw, order)
            if step is not None:
                steps.append(step)
                order += 1

        # 保证录制的测试用例以导航到目标站点开头
        if start_url and not (steps and steps[0].action.startswith("Navigate to")):
            nav_step = TestStepDraft(
                order=1,
                action=f"Navigate to {start_url}",
                expected="Page loads",
                code=json.dumps({"tool": "browser_navigate", "arguments": {"url": start_url}}),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"url": start_url},
            )
            steps.insert(0, nav_step)
            for idx, s in enumerate(steps, start=1):
                s.order = idx

        return TestCaseDraft(
            name=request.name,
            description=request.description
            or f"Recorded session from {start_url} ({len(steps)} steps).",
            priority=Priority(request.priority),
            source=CaseSource.RECORDER,
            target_kind=TargetKind.FE_WEB,
            tags=["recorder"],
            generated_from={
                "source": "RECORDER",
                "session_id": session_id,
                "start_url": start_url,
            },
            steps=steps,
        )

    def _event_to_step(self, raw: dict[str, Any], order: int) -> TestStepDraft | None:
        """把一个捕获的事件渲染成一个步骤，返回 ``None`` 表示丢弃。

        用 :class:`RecorderEvent` 做校验，使格式错误的条目（例如不完整的
        服务商 trace）被跳过，而不是让定稿过程崩掉。
        """
        try:
            event = RecorderEvent.model_validate(raw)
        except ValueError:
            return None

        if event.kind is RecorderEventKind.NAVIGATE:
            url = event.url or ""
            if url.startswith("about:") or url.startswith("chrome:"):
                return None
            return TestStepDraft(
                order=order,
                action=f"Navigate to {url}",
                expected="Page loads",
                code=json.dumps({"tool": "browser_navigate", "arguments": {"url": url}}),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data={"url": url},
            )
        if event.kind is RecorderEventKind.CLICK:
            selector = event.selector or ""
            step_args: dict[str, Any] = {"target": selector, "selector": selector}
            step_data: dict[str, Any] = {"selector": selector}
            if event.frame_selector:
                step_args["frame_selector"] = event.frame_selector
                step_data["frame_selector"] = event.frame_selector
            action_desc = f"Click {selector}"
            if event.frame_selector:
                action_desc += f" in frame {event.frame_selector}"
            return TestStepDraft(
                order=order,
                action=action_desc,
                expected="Element responds to click",
                code=json.dumps(
                    {
                        "tool": "browser_click",
                        "arguments": step_args,
                    }
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data=step_data,
            )
        if event.kind is RecorderEventKind.TYPE:
            return self._type_step(event, order)
        if event.kind is RecorderEventKind.SELECT:
            selector = event.selector or ""
            val = event.text or ""
            label = val
            data_dict = event.data or {}
            values = data_dict.get("values")
            if not isinstance(values, list) or not values:
                values = [val] if val else []

            if event.assertion and isinstance(event.assertion, dict):
                label = str(event.assertion.get("label") or val)
            action_desc = f"Select option '{label}' in {selector}"
            if event.frame_selector:
                action_desc += f" in frame {event.frame_selector}"
            step_args = {
                "target": selector,
                "values": [str(v) for v in values],
            }
            step_data = {
                "selector": selector,
                "value": val,
                "values": values,
                "label": label,
            }
            if event.frame_selector:
                step_args["frame_selector"] = event.frame_selector
                step_data["frame_selector"] = event.frame_selector
            return TestStepDraft(
                order=order,
                action=action_desc,
                expected=f"Option '{label}' is selected",
                code=json.dumps(
                    {
                        "tool": "browser_select_option",
                        "arguments": step_args,
                    }
                ),
                mcp_provider=_PROVIDER,
                target_kind=TargetKind.FE_WEB,
                data=step_data,
            )
        if event.kind is RecorderEventKind.UPLOAD:
            return self._upload_step(event, order)
        if event.kind is RecorderEventKind.SOLVE_CAPTCHA:
            return self._captcha_step(event, order)
        if event.kind is RecorderEventKind.ASSERT:
            return self._assert_step(event, order)
        if event.kind is RecorderEventKind.NETWORK:
            return self._network_step(event, order)
        return None

    def _captcha_step(self, event: RecorderEvent, order: int) -> TestStepDraft:
        image_selector = event.selector or "img"
        data = event.data or {}
        input_selector = str(data.get("input_selector") or "")
        force_uppercase = bool(data.get("force_uppercase", False))
        max_retries = int(str(data.get("max_retries") or 1))
        captcha_type = str(data.get("captcha_type") or "auto")

        action_desc = f"Solve CAPTCHA on {image_selector} into {input_selector or 'input'}"
        expected_desc = "CAPTCHA code is recognized and filled"

        step_args: dict[str, Any] = {
            "image_selector": image_selector,
            "input_selector": input_selector,
            "captcha_type": captcha_type,
            "force_uppercase": force_uppercase,
            "max_retries": max_retries,
        }
        if data.get("refresh_target"):
            step_args["refresh_target"] = str(data["refresh_target"])
        if event.frame_selector:
            step_args["frame_selector"] = event.frame_selector

        step_data: dict[str, Any] = {
            "action": "solve_captcha",
            "image_selector": image_selector,
            "input_selector": input_selector,
            "captcha_type": captcha_type,
            "force_uppercase": force_uppercase,
            "max_retries": max_retries,
        }
        if "refresh_target" in step_args:
            step_data["refresh_target"] = step_args["refresh_target"]
        if event.frame_selector:
            step_data["frame_selector"] = event.frame_selector

        return TestStepDraft(
            order=order,
            action=action_desc,
            expected=expected_desc,
            code=json.dumps(
                {
                    "tool": "browser_solve_captcha",
                    "arguments": step_args,
                }
            ),
            mcp_provider=_PROVIDER,
            target_kind=TargetKind.FE_WEB,
            data=step_data,
        )

    def _upload_step(self, event: RecorderEvent, order: int) -> TestStepDraft:
        selector = event.selector or ""
        data = event.data or {}
        fixture_paths: list[str] = []
        raw_paths = data.get("fixture_paths")
        if isinstance(raw_paths, list) and raw_paths:
            fixture_paths = [str(p) for p in raw_paths]
        elif data.get("fixture_path"):
            fixture_paths = [str(data["fixture_path"])]

        file_names = data.get("file_names")
        if not isinstance(file_names, list) or not file_names:
            file_name = str(data.get("file_name") or event.text or "sample.txt")
            file_names = [file_name]

        if not fixture_paths:
            fixture_paths = [f"fixtures/{name}" for name in file_names]

        if len(file_names) > 1:
            action_desc = f"Upload {len(file_names)} files ({', '.join(file_names)}) to {selector}"
            expected_desc = f"{len(file_names)} files are attached"
        else:
            action_desc = f"Upload file '{file_names[0]}' to {selector}"
            expected_desc = f"File '{file_names[0]}' is attached"

        return TestStepDraft(
            order=order,
            action=action_desc,
            expected=expected_desc,
            code=json.dumps(
                {
                    "tool": "browser_upload_file",
                    "arguments": {
                        "target": selector,
                        "selector": selector,
                        "file": fixture_paths[0],
                        "files": fixture_paths,
                    },
                }
            ),
            mcp_provider=_PROVIDER,
            target_kind=TargetKind.FE_WEB,
            data={
                "selector": selector,
                "file_name": file_names[0],
                "file_names": file_names,
                "fixture_path": fixture_paths[0],
                "fixture_paths": fixture_paths,
            },
        )

    def _assert_step(self, event: RecorderEvent, order: int) -> TestStepDraft:
        assertion = event.assertion or {}
        action_desc = str(
            assertion.get("description")
            or (
                f"Assert text of {event.selector}"
                if event.text
                else f"Assert element {event.selector or ''}"
            )
        )
        if event.frame_selector:
            action_desc += f" in frame {event.frame_selector}"
        expected_desc = str(assertion.get("expected", "condition holds"))
        func = str(assertion.get("code") or "")
        if not func:
            if event.selector and event.text:
                func = f"() => (document.querySelector({json.dumps(event.selector)})?.textContent || '').includes({json.dumps(event.text)})"
            elif event.selector:
                func = f"() => document.querySelector({json.dumps(event.selector)}) !== null"
            else:
                func = "() => true"
        step_args: dict[str, Any] = {"function": func}
        step_data: dict[str, Any] = {
            "assertion": assertion,
            "selector": event.selector,
            "text": event.text,
        }
        if event.frame_selector:
            step_args["frame_selector"] = event.frame_selector
            step_args["selector"] = event.selector
            step_args["target"] = event.selector
            if event.text:
                step_args["text"] = event.text
            step_data["frame_selector"] = event.frame_selector
        return TestStepDraft(
            order=order,
            action=action_desc,
            expected=expected_desc,
            code=json.dumps(
                {
                    "tool": "browser_evaluate",
                    "arguments": step_args,
                }
            ),
            mcp_provider=_PROVIDER,
            target_kind=TargetKind.FE_WEB,
            data=step_data,
        )

    def _type_step(self, event: RecorderEvent, order: int) -> TestStepDraft:
        """渲染一个 ``type`` 事件；被遮蔽（敏感）的值使用占位符。"""
        selector = event.selector or ""
        value = _PASSWORD_PLACEHOLDER if event.masked else (event.text or "")
        step_args: dict[str, Any] = {
            "target": selector,
            "selector": selector,
            "text": value,
        }
        step_data: dict[str, Any] = {"selector": selector, "masked": event.masked}
        if event.frame_selector:
            step_args["frame_selector"] = event.frame_selector
            step_data["frame_selector"] = event.frame_selector
        action_desc = f"Type into {selector}"
        if event.frame_selector:
            action_desc += f" in frame {event.frame_selector}"
        if event.text:
            if event.masked:
                step_data["encoded_value"] = base64.b64encode(event.text.encode("utf-8")).decode(
                    "ascii"
                )
            else:
                step_data["raw_value"] = event.text
        return TestStepDraft(
            order=order,
            action=action_desc,
            expected="Field accepts input",
            code=json.dumps(
                {
                    "tool": "browser_type",
                    "arguments": step_args,
                }
            ),
            mcp_provider=_PROVIDER,
            target_kind=TargetKind.FE_WEB,
            data=step_data,
        )

    def _network_step(self, event: RecorderEvent, order: int) -> TestStepDraft | None:
        """把 4xx/5xx 的 ``network`` 事件渲染成自动断言步骤（否则丢弃）。"""
        network = event.network or {}
        status = network.get("status")
        if not isinstance(status, int) or status < 400:
            return None
        url = network.get("url", event.url or "")
        return TestStepDraft(
            order=order,
            action=f"Assert response status for {url}",
            expected=f"Observed HTTP {status}",
            code=json.dumps(
                {
                    "tool": "browser_evaluate",
                    "arguments": {"function": f"() => window.__last_status === {status}"},
                }
            ),
            mcp_provider=_PROVIDER,
            target_kind=TargetKind.FE_WEB,
            data={"network": network},
        )
