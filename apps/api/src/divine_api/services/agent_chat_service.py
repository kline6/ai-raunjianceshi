"""Agent 对话（chat）服务（M3-12 / M3-13）。

经 SSE（``provider.stream_complete``）逐 token 流式发送助手回复，
并把该轮持久化为 ``AgentSession``（kind CONVERSATION）+ 其用户/代理
消息以便重放。当模型发出的是工具请求 JSON 而非散文时，会产出
一个 ``tool`` SSE 帧，**并**在 WS 网关
（``agent.tool.call``）上镜像，使 UI 能弹出确认（变更永远需要
显式确认——AUTONOMY.md §3 硬性约束）。

工具（M3-12 扩展）：面板模型可以立即调用只读工具
（``case.get``、``cases.search``）。变更类工具
（``case.update_meta``、``case.set_steps``）**绝不**由模型输出直接执行：
该请求被记录为 ``pending`` 的 :class:`AgentToolCall`，并以一张携带
不透明 ``call_id`` 的确认卡呈现。面板通过只重发该 ``call_id``
来批准；服务端执行**已存储**的参数，因此模型输出与自然语言文本
都无法授权一次写入（AUTONOMY.md §3
``conversation_can_mutate`` 硬性约束）。一次写入还要求 ``QA`` 或更高
角色与 ``assist`` 或更高工作区自主度，在此由服务端检查。

路由在流式发送前，对没有已校验证 LLM 的工作区以 409 拒绝。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from pydantic import ValidationError
from divine_agent.graphs._util import parse_json_object
from divine_agent.providers.base import ChatMessage, ModelCall
from divine_core.llm_credentials import ResolvedCredential
from divine_db.repositories.agent_sessions import AgentSessionCreate, AgentSessionRepo
from divine_db.repositories.projects import ProjectRepo
from divine_db.repositories.suites import SuiteRepo
from divine_db.repositories.test_cases import TestCaseRepo
from divine_db.repositories.workspace_capabilities import WorkspaceCapabilityRepo
from divine_shared.domain.enums import AgentSessionKind, AutonomyLevel, MessageRole, Role
from divine_shared.schemas.agent_chat import ChatRequest, ChatSseEvent

from divine_api.deps.scope import TenantContext
from divine_api.services.agent_tools import (
    TOOLS_PROMPT,
    WRITE_TOOLS,
    ToolDeniedError,
    ToolInputError,
    execute_tool,
)
from divine_api.services.llm_credentials import provider_for_credential
from divine_api.services.prompt_resolver import resolve_and_pin
from divine_api.services.test_case_service import TestCaseService

if TYPE_CHECKING:
    import uuid
    from collections.abc import AsyncIterator

    from arq.connections import ArqRedis
    from sqlalchemy.ext.asyncio import AsyncSession
    from divine_db.models.agent import AgentToolCall

# 向工作区 WS 频道发布 ``{"event", "data"}`` 信封。
WsPublish = Callable[[dict[str, object]], Awaitable[None]]

# 聊天发起的变更需要 QA 或更高角色**且** assist 或更高自主度
# （AUTONOMY.md：``conversation_can_mutate`` 在 ``manual`` 下为关）。
_WRITER_ROLES = frozenset({Role.QA, Role.ADMIN, Role.OWNER})
_MUTATION_AUTONOMY = frozenset({AutonomyLevel.ASSIST, AutonomyLevel.SEMI_AUTO, AutonomyLevel.AUTO})


class AgentChatService:
    def __init__(
        self, session: AsyncSession, *, ctx: TenantContext, arq: ArqRedis | None = None
    ) -> None:
        self._session = session
        self._arq = arq
        self._ctx = ctx
        self._workspace_id = ctx.workspace_id
        self._user_id: str | None = ctx.user_id or None

    @staticmethod
    def _strip_tool_fences(raw: str) -> str:
        """从模型回合中剥掉 <tool_call> 包装与 json 代码围栏。"""
        if "<tool_call>" not in raw and "```json" not in raw:
            return raw
        return (
            raw.replace("<tool_call>", "")
            .replace("</tool_call>", "")
            .replace("```json", "")
            .replace("```", "")
            .strip()
        )

    @staticmethod
    def _last_tool_envelope(raw: str) -> dict[str, object]:
        """返回模型回合中**最后一个** ``{"tool": ...}`` 对象。

                一个回合可能携带多个信封（例如先 case.get 再
                case.set_steps）；最后一个是更新的请求。
        """
        tool_obj: dict[str, object] = {}
        scan = raw
        while True:
            start = scan.find("{")
            if start == -1:
                break
            candidate = parse_json_object(scan[start:])
            if "tool" not in candidate:
                break
            tool_obj = candidate
            end_idx = scan.rfind("}")
            scan = scan[end_idx + 1 :] if end_idx != -1 else ""
        return tool_obj

    async def _mutation_blocked_reason(self) -> str | None:
        """返回聊天发起写入被拒的原因，允许时返回 ``None``。

                模型输出与自然语言文本在这里不携带任何权限——写入
                需要调用方真实的成员角色（``QA`` 或更高）与
                工作区自主度旋钮在 ``assist`` 或更高。
        """
        if self._ctx.role not in _WRITER_ROLES:
            return f"role '{self._ctx.role.value}' cannot edit test cases"
        capability = await WorkspaceCapabilityRepo(self._session).get(self._workspace_id)
        autonomy = capability.autonomy_level if capability is not None else AutonomyLevel.MANUAL
        if autonomy not in _MUTATION_AUTONOMY:
            return f"chat editing is disabled at '{autonomy.value}' autonomy"
        return None

    @staticmethod
    def _as_uuid(user_id: str | None) -> uuid.UUID | None:
        import uuid as _uuid

        try:
            return _uuid.UUID(user_id) if user_id else None
        except (ValueError, AttributeError):
            return None

    async def _approved_call_note(
        self,
        pending: AgentToolCall,
        *,
        repo: AgentSessionRepo,
        case_service: TestCaseService,
        agent_session_id: str,
    ) -> str:
        """执行一个已批准的待处理调用并结算其行。

                运行**已存储**的 ``tool_name`` / ``input``——请求体只携带了
                不透明 id。返回 ``TOOL RESULT`` 备注，供下一轮使用。
        """
        blocked = await self._mutation_blocked_reason()
        if blocked is not None:
            await repo.settle_tool_call(pending.id, status="rejected", error_msg=blocked)
            return f"TOOL RESULT {pending.tool_name}: {json.dumps({'error': blocked})}"
        try:
            result = await execute_tool(
                pending.tool_name,
                dict(pending.input),
                session=self._session,
                ctx=self._ctx,
                case_service=case_service,
                confirmed=True,
                arq=self._arq,
            )
        except ToolInputError as exc:
            await repo.settle_tool_call(pending.id, status="error", error_msg=str(exc))
            return f"TOOL RESULT {pending.tool_name}: {json.dumps({'error': str(exc)})}"
        except ToolDeniedError:
            await repo.settle_tool_call(pending.id, status="error", error_msg="permission denied")
            return f"TOOL RESULT {pending.tool_name}: permission denied."
        result_json = json.dumps(result, default=str)
        await repo.settle_tool_call(pending.id, status="completed", output=result)
        await repo.add_message(
            agent_session_id,
            role=MessageRole.TOOL,
            content=f"{pending.tool_name} executed (user-approved): {result_json}",
        )
        return (
            f"TOOL RESULT (user-approved execution of {pending.tool_name}): "
            f"{result_json}\nReport the outcome to the user concisely."
        )

    async def _record_pending_write(
        self,
        tool: str,
        arguments: dict[str, object],
        round_accumulated: str,
        *,
        repo: AgentSessionRepo,
        agent_session_id: str,
    ) -> tuple[dict[str, object] | None, str]:
        """对模型提议的写入做门禁并记录为 ``pending`` 调用。

                绝不执行该写入。返回 ``(payload, outcome)``，其中 outcome 为
                ``"stop"``（门禁拒绝；payload 为 ``{"error": reason}``）、``"retry"``
                （参数非法——让模型自行修正）或 ``"pending"``（已记录；等待
                批准；payload 为确认卡工具帧）。
        """
        blocked = await self._mutation_blocked_reason()
        if blocked is not None:
            return {"error": blocked}, "stop"
        try:
            WRITE_TOOLS[tool].model_validate(arguments)
        except ValidationError as exc:
            return {"error": exc.json(indent=None)}, "retry"
        turn_msg = await repo.add_message(
            agent_session_id, role=MessageRole.AGENT, content=round_accumulated
        )
        pending_call = await repo.add_tool_call(
            turn_msg.id, tool_name=tool, tool_input=arguments, status="pending"
        )
        return {
            "tool": tool,
            "arguments": arguments,
            "call_id": pending_call.id,
            "requires_approval": True,
            "agent_session_id": agent_session_id,
        }, "pending"

    async def stream(
        self,
        request: ChatRequest,
        *,
        credential: ResolvedCredential,
        model: str,
        publish: WsPublish | None = None,
    ) -> AsyncIterator[ChatSseEvent]:
        """流式发送助手回复；持久化会话 + 消息。"""
        # M5-3：遵从活跃的按工作区提示词分叉；不存在时
        # 回退到文件默认值。``resolve_and_pin`` 还会记录
        # 可复现性行，取代原先直接 read_prompt + ensure 的组合。
        prompt_content, prompt_row = await resolve_and_pin(
            self._session, workspace_id=self._workspace_id, prompt_name="converse"
        )
        repo = AgentSessionRepo(self._session)
        # 面板提供 id 时复用现有会话，使
        # 批准 / 拒绝的后续消息落在同一条可重放线程里。
        agent_session = None
        if request.session_id:
            existing = await repo.get_by_id(request.session_id)
            if existing is not None and existing.workspace_id == self._workspace_id:
                agent_session = existing
        if agent_session is None:
            agent_session = await repo.create(
                AgentSessionCreate(
                    workspace_id=self._workspace_id,
                    kind=AgentSessionKind.CONVERSATION,
                    model_id=model,
                    provider=credential.provider,
                    user_id=self._as_uuid(self._user_id),
                    prompt_version_id=prompt_row.id,
                    seed=request.seed,
                    temperature=0.3,
                )
            )

        # 持久化最新的用户回合（其余是已存储的先前上下文）。
        last_user = next((m for m in reversed(request.messages) if m.role == "user"), None)
        if last_user is not None:
            await repo.add_message(
                agent_session.id, role=MessageRole.USER, content=last_user.content
            )

        yield ChatSseEvent(kind="progress", data={"agent_session_id": agent_session.id})
        # 只捕获一次——工具循环内的 expire_all() 会使 ORM
        # 属性失效，之后访问 ``agent_session.id`` 会在 greenlet
        # 上下文之外惰性加载并搞崩流。
        agent_session_id = agent_session.id

        # 工具目录搭在系统提示词上，使模型知道请求
        # 信封的形态，以及哪些工具只读、哪些会变更。
        messages = [ChatMessage(role="system", content=prompt_content + TOOLS_PROMPT)]
        messages.extend(ChatMessage(role=m.role, content=m.content) for m in request.messages)

        case_service = TestCaseService(
            self._ctx,
            TestCaseRepo(self._session),
            SuiteRepo(self._session),
            ProjectRepo(self._session),
        )
        # 在待处理写入路径已把模型回合存为 AGENT 消息
        # （工具调用挂在它上面）时置位——不要重复写。
        agent_message_written = False

        # 批准路径：面板只发送服务端记录的待处理调用的
        # 不透明 ``call_id``。查它、重新检查变更门禁，
        # 并执行**已存储**的参数——模型输出绝不授权此事。
        approved = request.approved_tool
        if approved is not None:
            pending = await repo.get_pending_tool_call(
                approved.call_id, session_id=agent_session_id
            )
            if pending is None:
                messages.append(
                    ChatMessage(
                        role="user",
                        content=(
                            "TOOL RESULT: the approval reference is invalid or was already "
                            "used. Do not retry automatically; ask the user to resubmit."
                        ),
                    )
                )
            else:
                tool_data: dict[str, object] = {
                    "tool": pending.tool_name,
                    "arguments": pending.input,
                    "call_id": pending.id,
                    "confirmed": True,
                    "agent_session_id": agent_session_id,
                }
                if publish is not None:
                    await publish({"event": "agent.tool.call", "data": tool_data})
                yield ChatSseEvent(kind="tool", data=tool_data)
                note = await self._approved_call_note(
                    pending,
                    repo=repo,
                    case_service=case_service,
                    agent_session_id=agent_session_id,
                )
                messages.append(ChatMessage(role="user", content=note))
            await self._session.commit()
            self._session.expire_all()

        max_tool_rounds = 4
        for _round in range(max_tool_rounds):
            call = ModelCall(model=model, messages=messages, seed=request.seed, temperature=0.3)
            provider = provider_for_credential(credential)
            round_accumulated = ""
            async for chunk in provider.stream_complete(call):
                if chunk.delta:
                    round_accumulated += chunk.delta
                    yield ChatSseEvent(kind="token", data={"delta": chunk.delta})
                if chunk.done:
                    tokens_out = chunk.tokens_out

            raw = self._strip_tool_fences(round_accumulated)
            tool_obj = self._last_tool_envelope(raw)

            tool = tool_obj.get("tool")
            if not (isinstance(tool, str) and tool.strip()):
                accumulated = round_accumulated
                break

            arguments = tool_obj.get("arguments", {})
            arguments = arguments if isinstance(arguments, dict) else {}

            if tool in WRITE_TOOLS:
                # 写入**绝不**由模型输出执行。做门禁、记录一条
                # 待处理调用，并中止本回合——面板按 id 批准。
                frame_data, outcome = await self._record_pending_write(
                    tool,
                    arguments,
                    round_accumulated,
                    repo=repo,
                    agent_session_id=agent_session_id,
                )
                if outcome in ("stop", "retry"):
                    messages.append(
                        ChatMessage(
                            role="user",
                            content=f"TOOL RESULT {tool}: {json.dumps(frame_data)}",
                        )
                    )
                    if outcome == "stop":
                        accumulated = round_accumulated
                        break
                    await self._session.commit()
                    self._session.expire_all()
                    continue
                if publish is not None and frame_data is not None:
                    await publish({"event": "agent.tool.call", "data": frame_data})
                yield ChatSseEvent(kind="tool", data=frame_data or {})
                await self._session.commit()
                accumulated = round_accumulated
                agent_message_written = True
                break

            # 只读工具——可立即运行并把结果回喂模型。
            tool_data = {
                "tool": tool,
                "arguments": arguments,
                "call_id": None,
                "requires_approval": False,
                "agent_session_id": agent_session_id,
            }
            if publish is not None:
                await publish({"event": "agent.tool.call", "data": tool_data})
            yield ChatSseEvent(kind="tool", data=tool_data)
            try:
                result = await execute_tool(
                    tool,
                    arguments,
                    session=self._session,
                    ctx=self._ctx,
                    case_service=case_service,
                    confirmed=False,
                )
                result_json = json.dumps(result, default=str)
            except ToolInputError as exc:
                result_json = json.dumps({"error": str(exc)})
            except ToolDeniedError:
                # 防御性：某个写入工具未经批准走到这里——中止。
                accumulated = round_accumulated
                break
            messages.append(ChatMessage(role="user", content=f"TOOL RESULT {tool}: {result_json}"))
            # 持久化并在下一轮读取工具刚写入的行之前
            # 丢弃过期的 identity-map 状态。提交（不只是过期化）
            # 是必需的：过期 ORM 对象在之后于本生成器中重读时
            # 会在 greenlet 上下文之外惰性加载。
            await self._session.commit()
            self._session.expire_all()
        else:
            accumulated = round_accumulated

        if not agent_message_written:
            await repo.add_message(agent_session_id, role=MessageRole.AGENT, content=accumulated)
        await repo.complete(agent_session_id, tokens_out=tokens_out)
        await self._session.commit()

        yield ChatSseEvent(
            kind="done",
            data={
                "agent_session_id": agent_session_id,
                "content": accumulated,
                "tokens_out": tokens_out,
            },
        )
