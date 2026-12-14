"""代理对话（chat）的 I/O schema（M3-12 / M3-13）。

``POST /agent/chat`` 接收消息历史，并以 SSE token 帧
（``event: token``）流式返回助手回复；当模型请求工具调用时发出 ``tool`` 帧
（在 WS 网关上同步镜像），结束时发出携带完整内容 + 用量 的 ``done`` 帧。
需要已校验的工作区 LLM。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessageInput(BaseModel):
    """对话历史中的一轮先前消息。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    role: Literal["user", "assistant", "system", "tool"]
    content: Annotated[str, Field(min_length=1, max_length=100_000)]


class ChatRequest(BaseModel):
    """``POST /agent/chat`` 的请求体 —— 进行中的历史 + 可选会话 id。"""

    model_config = ConfigDict(str_strip_whitespace=True)

    messages: Annotated[list[ChatMessageInput], Field(min_length=1, max_length=100)]
    session_id: str | None = None
    #: 本轮向某个具体模型提问，而非工作区默认模型。
    #: 仅面板局部，因此绝不改写执行器所读的工作区配置。
    model: Annotated[str | None, Field(max_length=200)] = None
    seed: int | None = None
    approved_tool: ConfirmedTool | None = None


class ConfirmedTool(BaseModel):
    """用户对某个待定工具调用的批准。

    只有服务端记录的待定调用的不透明 ``call_id`` 会过网 ——
    工具名与参数从数据库行回读，因此
    模型输出与自然语言文本都无法授权写操作。
    """

    call_id: Annotated[str, Field(min_length=1, max_length=64)]


class ChatSseEvent(BaseModel):
    """一帧 SSE。``kind`` 即 SSE 的 ``event:`` 字段。"""

    kind: Literal["progress", "token", "tool", "done", "error"]
    data: dict[str, object]
