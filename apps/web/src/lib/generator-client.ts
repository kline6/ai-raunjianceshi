import { api } from "@/lib/api-client";
import type { components } from "@/lib/api-types";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

// ---------------------------------------------------------------------------
// 确定性生成器客户端（M2-5）。
//
// OpenAPI 与爬虫生成器用 Server-Sent Events 流式推送其生命周期；
// axios 会缓冲整个响应，因此这两个改用 `fetch` 加
// 手写 SSE 帧解析器。录制相关端点是普通的
// 请求/响应，因此复用共享的 axios `api` 实例（它也会
// 通过请求拦截器注入 `X-Workspace-Id` 请求头）。
//
// `case` 只表示已生成一条草稿；PRD 在输出所有用例后才提交事务。
// 只有 `complete` 才表示草稿已保存到目标测试集。
// ---------------------------------------------------------------------------

export type OpenApiGenerateRequest = components["schemas"]["OpenApiGenerateRequest"];
export type CrawlerGenerateRequest = components["schemas"]["CrawlerGenerateRequest"];
export type RecorderSessionStartRequest = components["schemas"]["RecorderSessionStartRequest"];
export type RecorderSessionStartResponse = components["schemas"]["RecorderSessionStartResponse"] & {
  is_headed?: boolean;
  workspace_id?: string;
};
export type RecorderFinalizeRequest = components["schemas"]["RecorderFinalizeRequest"];
export type TestCaseDetail = components["schemas"]["TestCaseDetail"];

/** `case` SSE 帧所暴露的一条生成用例。 */
export interface GeneratorCaseEvent {
  public_id: string;
  name: string;
  case_kind: string | null;
  tags: string[];
}

/** 生命周期标记（`parsed` / `crawling` / …）。 */
export interface GeneratorProgressEvent {
  phase: string;
  generator_run_id?: string;
}

export interface PrdCoverage {
  status: "matched" | "incomplete" | "not_assessed";
  attempts: number;
  matched: string[];
  missing: string[];
}

/** 终态成功帧 —— 用例已持久化到 `target_suite_id`。 */
export interface GeneratorCompleteEvent {
  generator_run_id: string;
  target_suite_id: string;
  cases_created: number;
  public_ids: string[];
  duration_ms: number;
  coverage?: PrdCoverage;
}

/** 带内失败帧（例如无效的 OpenAPI spec）。 */
export interface GeneratorErrorEvent {
  code: string;
  message: string;
  reason?: string;
  partial?: GeneratorCompleteEvent;
}

export interface GeneratorStreamHandlers {
  onProgress?: (event: GeneratorProgressEvent) => void;
  onCase?: (event: GeneratorCaseEvent) => void;
  onComplete?: (event: GeneratorCompleteEvent) => void;
  onError?: (event: GeneratorErrorEvent) => void;
}

// 对齐 api-client 的 base URL 接缝，使 MSW 在 jsdom 下能拦截请求。
const isTestEnv = typeof process !== "undefined" && process.env["NODE_ENV"] === "test";
const SSE_BASE = isTestEnv ? "http://localhost/api/v1" : "/api/v1";

function streamHeaders(): HeadersInit {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const wsId = useActiveWorkspace.getState().workspaceId;
  if (wsId) headers["X-Workspace-Id"] = wsId;
  return headers;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseSummary(data: Record<string, unknown>): GeneratorCompleteEvent | null {
  if (
    typeof data.cases_created !== "number" || !Number.isInteger(data.cases_created) ||
    data.cases_created < 0 || typeof data.target_suite_id !== "string" ||
    !Array.isArray(data.public_ids) || !data.public_ids.every((id) => typeof id === "string")
  ) return null;
  let coverage: PrdCoverage | undefined;
  if (data.coverage !== undefined) {
    const c = data.coverage;
    if (
      !isObject(c) || (c.status !== "matched" && c.status !== "incomplete" && c.status !== "not_assessed") ||
      (c.attempts !== 1 && c.attempts !== 2) ||
      !Array.isArray(c.matched) || !c.matched.every((item) => typeof item === "string") ||
      !Array.isArray(c.missing) || !c.missing.every((item) => typeof item === "string") ||
      (c.status === "incomplete") !== (c.missing.length > 0) ||
      (c.status === "matched" && c.matched.length === 0)
    ) return null;
    coverage = { status: c.status, attempts: c.attempts, matched: c.matched, missing: c.missing };
  }
  return {
    cases_created: data.cases_created,
    target_suite_id: data.target_suite_id,
    public_ids: data.public_ids,
    generator_run_id: typeof data.generator_run_id === "string" ? data.generator_run_id : "",
    duration_ms: typeof data.duration_ms === "number" ? data.duration_ms : 0,
    ...(coverage ? { coverage } : {}),
  };
}

/** 把单个 SSE 帧块（`event: …\ndata: …`）解析成带类型的派发对象。 */
function dispatchFrame(block: string, handlers: GeneratorStreamHandlers): void {
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (dataLines.length === 0) return;
  const invalid = () => handlers.onError?.({ code: "INVALID_STREAM", message: "" });
  let data: unknown;
  try {
    data = JSON.parse(dataLines.join("\n"));
  } catch {
    invalid();
    return;
  }
  if (!isObject(data)) {
    invalid();
    return;
  }
  switch (eventName) {
    case "progress":
      if (typeof data.phase !== "string") return invalid();
      handlers.onProgress?.({ phase: data.phase, ...(typeof data.generator_run_id === "string" ? { generator_run_id: data.generator_run_id } : {}) });
      break;
    case "case":
      if (
        typeof data.public_id !== "string" || !data.public_id.trim() ||
        typeof data.name !== "string" || !data.name.trim() ||
        (data.case_kind != null && typeof data.case_kind !== "string")
      ) return invalid();
      handlers.onCase?.({
        public_id: data.public_id,
        name: data.name,
        case_kind: data.case_kind ?? null,
        tags: Array.isArray(data.tags) ? data.tags.filter((tag): tag is string => typeof tag === "string") : [],
      });
      break;
    case "complete": {
      const summary = parseSummary(data);
      if (!summary || summary.coverage?.status === "incomplete") return invalid();
      handlers.onComplete?.(summary);
      break;
    }
    case "error": {
      if (typeof data.message !== "string") return invalid();
      const partial = data.code === "PRD_COVERAGE_INCOMPLETE" ? parseSummary(data) : null;
      if (data.code === "PRD_COVERAGE_INCOMPLETE" && partial?.coverage?.status !== "incomplete") return invalid();
      handlers.onError?.({
        code: typeof data.code === "string" ? data.code : "GENERATION_FAILED",
        message: data.message,
        ...(partial ? { partial } : {}),
        ...(typeof data.reason === "string" ? { reason: data.reason } : {}),
      });
      break;
    }
    default:
      break;
  }
}

async function streamGenerator(
  path: string,
  body: unknown,
  handlers: GeneratorStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${SSE_BASE}${path}`, {
    method: "POST",
    headers: streamHeaders(),
    credentials: "include",
    body: JSON.stringify(body),
    ...(isTestEnv ? {} : signal ? { signal } : {}),
  });

  if (!res.ok || res.body === null) {
    // 流建立前的失败（例如 404 测试集不存在）会以 JSON 错误
    // 响应体到来，而不是 SSE 帧。让它走同一条错误通道暴露出去。
    let code = "REQUEST_FAILED";
    let message = `Generator request failed (${res.status})`;
    try {
      const parsed: unknown = await res.json();
      if (isObject(parsed)) {
        const detail = isObject(parsed.detail) ? parsed.detail : parsed;
        const error = isObject(detail.error) ? detail.error : detail;
        if (typeof error.code === "string") code = error.code;
        if (typeof error.message === "string") message = error.message;
        else if (typeof parsed.detail === "string") message = parsed.detail;
      }
    } catch {
      /* 非 JSON 响应体 —— 保留通用消息 */
    }
    handlers.onError?.({ code, message });
    return;
  }

  let terminal = false;
  const dispatch = (frame: string): void => {
    if (terminal || !frame.trim()) return;
    dispatchFrame(frame, {
      ...handlers,
      onComplete: (event) => {
        terminal = true;
        handlers.onComplete?.(event);
      },
      onError: (event) => {
        terminal = true;
        handlers.onError?.(event);
      },
    });
  };
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");
    // SSE 帧以空行分隔。
    let sep = buffer.indexOf("\n\n");
    while (sep !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      dispatch(frame);
      if (terminal) {
        // A completed transaction must not become a failed run if the transport later closes.
        await reader.cancel().catch(() => {});
        return;
      }
      sep = buffer.indexOf("\n\n");
    }
  }
  dispatch(buffer + decoder.decode());
  if (!terminal && !signal?.aborted) {
    handlers.onError?.({ code: "INCOMPLETE_STREAM", message: "" });
  }
}

export function generatePrd(
  body: components["schemas"]["PrdGenerateRequest"],
  handlers: GeneratorStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  return streamGenerator("/generators/prd", body, handlers, signal);
}

/** `POST /generators/openapi` —— 从 OpenAPI spec 流式生成契约测试集。 */
export function generateOpenApi(
  body: OpenApiGenerateRequest,
  handlers: GeneratorStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  return streamGenerator("/generators/openapi", body, handlers, signal);
}

/** `POST /generators/crawler` —— 通过爬取 URL 流式生成冒烟/表单测试集。 */
export function generateCrawler(
  body: CrawlerGenerateRequest,
  handlers: GeneratorStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  return streamGenerator("/generators/crawler", body, handlers, signal);
}

/** `POST /generators/recorder/sessions` —— 开启实时浏览器录制会话。 */
export async function startRecorderSession(
  body: RecorderSessionStartRequest,
): Promise<RecorderSessionStartResponse> {
  const res = await api.post<RecorderSessionStartResponse>("/generators/recorder/sessions", body);
  return res.data;
}

/** `POST /generators/recorder/sessions/:id/finalize` —— 捕获的事件 → DRAFT 用例。 */
export async function finalizeRecorderSession(
  sessionId: string,
  body: RecorderFinalizeRequest,
): Promise<TestCaseDetail> {
  const res = await api.post<TestCaseDetail>(
    `/generators/recorder/sessions/${sessionId}/finalize`,
    body,
  );
  return res.data;
}

/** `DELETE /generators/recorder/sessions/:id` —— 取消进行中的会话。 */
export async function cancelRecorderSession(sessionId: string): Promise<void> {
  await api.delete(`/generators/recorder/sessions/${sessionId}`);
}

import type { RecorderLiveEvent } from "./ws-client";

export type RecorderCapturedEvent = RecorderLiveEvent;

export interface RecorderSessionDetail {
  id: string;
  workspace_id: string;
  project_id: string;
  start_url: string;
  status: string;
  ws_room: string;
  browser_url?: string | null;
  is_headed_active?: boolean;
  hud_finished?: boolean;
  captured_events_count: number;
  captured_events: RecorderCapturedEvent[];
  expires_at: string;
  started_at: string;
}

/** `GET /generators/recorder/sessions/:id` —— 取会话详情 + 已捕获事件。 */
export async function getRecorderSession(sessionId: string): Promise<RecorderSessionDetail> {
  const res = await api.get<RecorderSessionDetail>(`/generators/recorder/sessions/${sessionId}`);
  return res.data;
}

/** `POST /generators/recorder/sessions/:id/resume` —— 为进行中的会话重新打开浏览器。 */
export async function resumeRecorderSession(
  sessionId: string,
): Promise<RecorderSessionStartResponse> {
  const res = await api.post<RecorderSessionStartResponse>(
    `/generators/recorder/sessions/${sessionId}/resume`,
    {},
  );
  return res.data;
}

/** `PUT /generators/recorder/sessions/:id/sync` —— 更新已捕获事件列表。 */
export async function syncRecorderSession(
  sessionId: string,
  events: RecorderCapturedEvent[],
): Promise<{ ok: boolean; count: number }> {
  const res = await api.put<{ ok: boolean; count: number }>(
    `/generators/recorder/sessions/${sessionId}/sync`,
    { events },
  );
  return res.data;
}


