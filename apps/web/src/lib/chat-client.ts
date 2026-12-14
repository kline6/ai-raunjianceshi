import { useActiveWorkspace } from "@/stores/use-active-workspace";

// ---------------------------------------------------------------------------
// 代理对话（chat）客户端（M3-12 / M3-13）。
//
// `POST /agent/chat` 以 SSE token 帧流式返回助手回复；axios 会
// 缓冲整个响应，因此这里改用 `fetch` + 手写 SSE 帧
// 解析器（与确定性生成器客户端同一套做法）。工具调用
// 请求以 `tool` 帧到达（WS 网关上也有同样的镜像）。
// ---------------------------------------------------------------------------

export interface ChatMessageInput {
  role: "user" | "assistant" | "system" | "tool";
  content: string;
}

/** 整行（或以之开头）为 `{"tool": …}` 请求信封的行。 */
const TOOL_ENVELOPE_LINE = /^\s*[[{]?\s*\{\s*"tool"\s*:/;

/**
 * 显示前先剥掉助手回合里的内联工具调用语法：模型有时会把
 * 调用叙述成裸的 `{"tool": …}` JSON（或 `<tool_call>` /
 * ```json 围栏）。真正驱动确认卡片的是结构化的 `tool` SSE 帧，
 * 所以气泡里的原始 JSON 只是噪音。
 *
 * 按行处理：模型会把每个信封单独放一行，因此丢掉以工具对象
 * 开头的行即可清掉噪音，不必做括号配平扫描。
 */
export function stripToolEnvelopes(raw: string): string {
  return raw
    .replaceAll("<tool_call>", "")
    .replaceAll("</tool_call>", "")
    .replaceAll("```json", "")
    .replaceAll("```", "")
    .split("\n")
    .filter((line) => !TOOL_ENVELOPE_LINE.test(line))
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export interface ChatToolEvent {
  tool: string;
  arguments: Record<string, unknown>;
  agent_session_id: string;
  /**
   * 变更类工具在服务端记录的待确认调用的不透明 id；只读工具
   * 已执行完则为 `null`。批准时只发送这个 id ——
   * 服务端会从自己那行记录里读回工具名 + 参数。
   */
  call_id?: string | null;
  requires_approval?: boolean;
}

export interface ChatDoneEvent {
  agent_session_id: string;
  content: string;
  tokens_out: number;
}

export interface ChatStreamHandlers {
  onProgress?: (sessionId: string) => void;
  onToken?: (delta: string) => void;
  onTool?: (event: ChatToolEvent) => void;
  onDone?: (event: ChatDoneEvent) => void;
  onError?: (message: string) => void;
}

const isTestEnv = typeof process !== "undefined" && process.env["NODE_ENV"] === "test";
const SSE_BASE = isTestEnv ? "http://localhost/api/v1" : "/api/v1";

/** 回放已存储的对话：按顺序的 [{role, content}, ...]。 */
export async function fetchChatHistory(sessionId: string): Promise<ChatMessageInput[]> {
  const wsId = useActiveWorkspace.getState().workspaceId;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (wsId) headers["X-Workspace-Id"] = wsId;
  const res = await fetch(`${SSE_BASE}/agent/chat/${sessionId}/history`, { headers });
  if (!res.ok) return [];
  const body = (await res.json()) as { role: string; content: string }[];
  return body.map((m) => ({ role: m.role as ChatMessageInput["role"], content: m.content }));
}

function streamHeaders(): HeadersInit {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const wsId = useActiveWorkspace.getState().workspaceId;
  if (wsId) headers["X-Workspace-Id"] = wsId;
  return headers;
}

function dispatchFrame(block: string, handlers: ChatStreamHandlers): void {
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (dataLines.length === 0) return;
  const data = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
  switch (eventName) {
    case "progress":
      handlers.onProgress?.(String(data["agent_session_id"] ?? ""));
      break;
    case "token":
      handlers.onToken?.(String(data["delta"] ?? ""));
      break;
    case "tool":
      handlers.onTool?.(data as unknown as ChatToolEvent);
      break;
    case "done":
      handlers.onDone?.(data as unknown as ChatDoneEvent);
      break;
    case "error":
      handlers.onError?.(String(data["message"] ?? "Chat failed."));
      break;
    default:
      break;
  }
}

/** 通过 SSE 流式返回对话模式的回复。 */
export async function streamChat(
  messages: ChatMessageInput[],
  handlers: ChatStreamHandlers,
  signal?: AbortSignal,
  options?: {
    approvedTool?: ChatToolEvent | null;
    sessionId?: string | null;
    model?: string | null;
  },
): Promise<void> {
  const body: Record<string, unknown> = { messages };
  if (options?.sessionId) body["session_id"] = options.sessionId;
  // 面板内的局部选择。缺省表示“沿用工作区已配置的那个”。
  if (options?.model) body["model"] = options.model;
  if (options?.approvedTool?.call_id) {
    // 只有不透明的调用 id 过线 —— 参数归服务端所有。
    body["approved_tool"] = { call_id: options.approvedTool.call_id };
  }
  const res = await fetch(`${SSE_BASE}/agent/chat`, {
    method: "POST",
    headers: streamHeaders(),
    credentials: "include",
    body: JSON.stringify(body),
    signal: signal ?? null,
  });

  if (!res.ok || res.body === null) {
    // 优先用服务端自己的理由：409 并不总是“未配置 LLM”，
    // 400 则从不是，所以用一句固定文案把它盖掉，正是让
    // 真实原因（凭证被拒、该服务商并不提供
    // 的那个模型）变成“去配置已经配好的东西”这类提示的方式。
    let message: string | null = null;
    try {
      const parsed = (await res.json()) as { detail?: string; message?: string };
      message = parsed.detail ?? parsed.message ?? null;
    } catch {
      /* 非 JSON 响应体 —— 落到基于状态码的消息 */
    }
    if (message === null && res.status === 409) {
      message = "Configure an LLM in Settings → LLM to chat with the agent.";
    }
    handlers.onError?.(message ?? `Chat request failed (${res.status})`);
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep = buffer.indexOf("\n\n");
    while (sep !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      if (frame.trim().length > 0) dispatchFrame(frame, handlers);
      sep = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim().length > 0) dispatchFrame(buffer, handlers);
}
