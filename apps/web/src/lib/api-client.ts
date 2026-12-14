import axios, { type AxiosError, type AxiosInstance } from "axios";

import type { components, paths } from "@/lib/api-types";
import { parseUtcDate } from "@/lib/date";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly retryable: boolean,
    public readonly details?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

interface ApiErrorEnvelope {
  code?: string;
  message?: string;
  details?: Record<string, unknown>;
}

interface ApiErrorBody {
  code?: string;
  message?: string;
  detail?: string | { error?: ApiErrorEnvelope; [key: string]: unknown };
  error?: ApiErrorEnvelope;
  details?: Record<string, unknown>;
}

// 测试接缝：在 Vitest（jsdom）里需要绝对源，axios 的 http
// 适配器才能被 MSW 拦截。生产环境的浏览器代码会把
// 相对路径按 window.location.origin 解析。
const TEST_ORIGIN = "http://localhost";
const isTestEnv = typeof process !== "undefined" && process.env["NODE_ENV"] === "test";

function createClient(): AxiosInstance {
  const inst = axios.create({
    baseURL: isTestEnv ? `${TEST_ORIGIN}/api/v1` : "/api/v1",
    withCredentials: true,
    timeout: 30_000,
    ...(isTestEnv ? { adapter: "http" as const } : {}),
  });

  // 请求拦截器 —— 附加 `X-Workspace-Id` 请求头。
  //
  // M1a 后端的 `require_workspace_membership` 依赖在缺失
  // 该请求头时，对每个已认证端点返回 400。我们同步地（不经过
  // React）从持久化的 active-workspace store 读取，因此每次
  // 出站 axios 调用都会透明地带上这个头。
  inst.interceptors.request.use((config) => {
    const wsId = useActiveWorkspace.getState().workspaceId;
    if (wsId && config.headers && !config.headers.has("X-Workspace-Id")) {
      config.headers["X-Workspace-Id"] = wsId;
    }
    return config;
  });

  inst.interceptors.response.use(
    (response) => response,
    (err: AxiosError<ApiErrorBody>) => {
      const status = err.response?.status ?? 0;
      const data = err.response?.data;
      const detailObj =
        typeof data?.detail === "object" && data.detail !== null
          ? (data.detail as Record<string, unknown>)
          : undefined;
      const errorObj =
        (typeof detailObj?.["error"] === "object" && detailObj["error"] !== null
          ? (detailObj["error"] as ApiErrorEnvelope)
          : (detailObj as ApiErrorEnvelope | undefined)) ?? data?.error;
      const code = errorObj?.code ?? data?.code ?? "UNKNOWN";
      const message =
        errorObj?.message ??
        (typeof data?.detail === "string" ? data.detail : undefined) ??
        data?.message ??
        err.message;
      const details = errorObj?.details ?? data?.details;

      // A post-validation refresh can transiently return 401. Retry only this
      // read once. Real session expiry still takes the usual login path.
      if (status === 401 && err.config?.method === "get" &&
          /^\/workspaces\/[^/]+\/llm-config$/.test(err.config.url ?? "") &&
          !err.config.headers.has("X-Divine-Config-Retry")) {
        err.config.headers.set("X-Divine-Config-Retry", "1");
        return inst.request(err.config);
      }

      // 只有在用户“不在”登录页时，401 才跳转 /login。
      // 没有这个守卫，`_app.beforeLoad` 从
      // `/auth/me` 拿到的 401 会在 `<Login>` 短暂渲染期间
      // 造成整页重载 + 双重跳转循环，而此时
      // TanStack Router 还在解析它自己的路由级重定向。
      if (
        status === 401 &&
        typeof window !== "undefined" &&
        !window.location.pathname.startsWith("/login") &&
        !window.location.pathname.startsWith("/accept-invite")
      ) {
        const next = encodeURIComponent(window.location.pathname);
        window.location.assign(`/login?next=${next}`);
      }
      if (
        status === 403 &&
        (code === "WORKSPACE_MEMBERSHIP_REVOKED" ||
          (typeof message === "string" && message.toLowerCase().includes("not a member of the requested workspace"))) &&
        typeof window !== "undefined" &&
        !window.location.pathname.startsWith("/login") &&
        !window.location.pathname.startsWith("/accept-invite")
      ) {
        const currentWsId = useActiveWorkspace.getState().workspaceId;
        window.dispatchEvent(
          new CustomEvent("divine:workspace_membership_revoked", {
            detail: { workspaceId: currentWsId },
          }),
        );
      }
      const retryable = status === 0 || status >= 500;
      throw new ApiError(status, code, message, retryable, details);
    },
  );

  return inst;
}

export const api: AxiosInstance = createClient();
export type Paths = paths;

// ---------------------------------------------------------------------------
// 带类型的 REST 辅助函数 —— `api.get` 的薄封装。不需要完整
// `useQuery` 生命周期的页面（例如一次性的签名 URL 拉取）直接调用
// 它们。每个辅助函数返回 OpenAPI 生成的响应体结构。
// ---------------------------------------------------------------------------

export type RunDetail = components["schemas"]["RunDetail"] & {
  errorMessage?: string | null;
  error_message?: string | null;
};
type RunStepPublic = components["schemas"]["RunStepPublic"];
type ArtifactPublic = components["schemas"]["ArtifactPublic"];
type ArtifactSignedUrl = components["schemas"]["ArtifactSignedUrl"];

/** ``GET /runs/:id`` —— 运行详情，含计算出的摘要。 */
export async function fetchRun(runId: string): Promise<RunDetail> {
  const res = await api.get<RunDetail>(`/runs/${runId}`);
  return res.data;
}

/** ``GET /runs/:id/steps`` —— 所有已记录的步骤（M1c 不分页）。
 * 该端点返回裸数组（`list[RunStepPublic]`），因此这里包一层。 */
export async function fetchRunSteps(runId: string): Promise<{ items: RunStepPublic[] }> {
  const res = await api.get<RunStepPublic[] | { items: RunStepPublic[] }>(`/runs/${runId}/steps`);
  return { items: Array.isArray(res.data) ? res.data : res.data.items };
}

/** ``GET /runs/:id/artifacts`` —— 裸数组（`list[ArtifactPublic]`）；包一层。 */
export async function fetchRunArtifacts(runId: string): Promise<{ items: ArtifactPublic[] }> {
  const res = await api.get<ArtifactPublic[] | { items: ArtifactPublic[] }>(
    `/runs/${runId}/artifacts`,
  );
  return { items: Array.isArray(res.data) ? res.data : res.data.items };
}

/** ``GET /runs/:id/artifacts/:artifactId`` —— 预签名 S3 URL + 元数据。 */
export async function fetchRunSignedUrl(
  runId: string,
  artifactId: string,
): Promise<ArtifactSignedUrl> {
  const res = await api.get<ArtifactSignedUrl>(`/runs/${runId}/artifacts/${artifactId}`);
  return res.data;
}

/** 运行详情 Code 页签所用的生成测试源码（Phase 2 生命周期摄取）。 */
interface TestCaseCode {
  automation_code?: string | null;
  automationCode?: string | null;
  description?: string | null;
}

/** ``GET /test-cases/:id`` —— 只读取已持久化的生成源码。 */
export async function fetchTestCaseCode(caseId: string): Promise<string | null> {
  const res = await api.get<TestCaseCode>(`/test-cases/${caseId}`);
  return res.data.automation_code ?? res.data.automationCode ?? null;
}

/** ``GET /test-cases/:id`` —— 只读取人可读的用例描述。 */
export async function fetchTestCaseDescription(caseId: string): Promise<string | null> {
  const res = await api.get<TestCaseCode>(`/test-cases/${caseId}`);
  return res.data.description ?? null;
}

/** ``GET /test-cases/:id/steps`` —— 读取该用例的计划步骤定义。 */
export async function fetchTestCaseSteps(
  caseId: string,
): Promise<components["schemas"]["TestStepPublic"][]> {
  const res = await api.get<components["schemas"]["TestStepPublic"][]>(
    `/test-cases/${caseId}/steps`,
  );
  return res.data;
}

export type CaseArtifactPublic = components["schemas"]["CaseArtifactPublic"];

/** ``GET /test-cases/:id/artifacts`` —— 该用例在所有运行中的历史产物。 */
export async function fetchCaseArtifacts(
  caseId: string,
): Promise<{ items: CaseArtifactPublic[] }> {
  const res = await api.get<CaseArtifactPublic[] | { items: CaseArtifactPublic[] }>(
    `/test-cases/${caseId}/artifacts`,
  );
  return { items: Array.isArray(res.data) ? res.data : (res.data.items ?? []) };
}

export type CaseRunPublic = components["schemas"]["CaseRunPublic"];

/** ``GET /test-cases/:id/runs`` —— 执行过该用例的历史运行。 */
export async function fetchCaseRuns(
  caseId: string,
): Promise<{ items: CaseRunPublic[] }> {
  const res = await api.get<CaseRunPublic[] | { items: CaseRunPublic[] }>(
    `/test-cases/${caseId}/runs`,
  );
  return { items: Array.isArray(res.data) ? res.data : (res.data.items ?? []) };
}

// ---------------------------------------------------------------------------
// 截图差异阈值（M12-3 —— 按用例覆盖像素差异阈值）。
// ---------------------------------------------------------------------------

interface TestCaseDiffThreshold {
  diff_threshold?: number | null;
  diffThreshold?: number | null;
}

/** ``GET /test-cases/:id`` —— 只读取已持久化的差异阈值覆盖值。 */
export async function fetchTestCaseDiffThreshold(caseId: string): Promise<number | null> {
  const res = await api.get<TestCaseDiffThreshold>(`/test-cases/${caseId}`);
  return res.data.diff_threshold ?? res.data.diffThreshold ?? null;
}

/**
 * ``PATCH /test-cases/:id`` —— 为 {@link ScreenshotDiffViewer} 持久化
 * 按用例的像素差异阈值覆盖值（0-255）。传 `null` 可清除覆盖值
 * 并回退到 `DEFAULT_PIXEL_THRESHOLD`。
 */
export async function updateTestCaseDiffThreshold(
  caseId: string,
  diffThreshold: number | null,
): Promise<void> {
  await api.patch(`/test-cases/${caseId}`, { diffThreshold });
}

type RunLogPage = components["schemas"]["RunLogPage"];

/** ``GET /runs/:id/logs`` —— 持久化的日志流（M4-10 时间旅行回放读它）。 */
export async function fetchRunLogs(runId: string, limit = 500): Promise<RunLogPage> {
  const res = await api.get<RunLogPage>(`/runs/${runId}/logs`, { params: { limit } });
  return res.data;
}

// ---------------------------------------------------------------------------
// 时间旅行回放的状态增量（M5-1）。
// ---------------------------------------------------------------------------

/** 某步骤状态相对上一步骤的单键变化。 */
export interface StateChange {
  path: string;
  op: "added" | "removed" | "changed";
  before?: string | null;
  after?: string | null;
}

/** 一个回放步骤，含捕获的快照 + 计算出的增量。 */
export interface RunReplayStep {
  id: string;
  stepOrder: number;
  casePublicId: string;
  outcome: string;
  durationMs?: number | null;
  startedAt?: string | null;
  errorMessage?: string | null;
  stateSnapshot?: Record<string, unknown> | null;
  delta: StateChange[];
}

export interface RunReplay {
  runId: string;
  steps: RunReplayStep[];
}

/** ``GET /runs/:id/replay`` —— 有序步骤 + 每步状态增量（M5-1）。 */
export async function fetchRunReplay(runId: string): Promise<RunReplay> {
  const res = await api.get<RunReplay>(`/runs/${runId}/replay`);
  return res.data;
}

// ---------------------------------------------------------------------------
// 工作区提示词分叉 —— 覆盖文件默认值的数据库层（M5-3）。
// ---------------------------------------------------------------------------

export interface PromptDefault {
  name: string;
  baseVersion: string;
  hasActiveFork: boolean;
  activeForkVersion?: number | null;
}

export interface PromptFork {
  id: string;
  promptName: string;
  baseVersion: string;
  forkVersion: number;
  label?: string | null;
  isActive: boolean;
  hash: string;
  content?: string | null;
  createdAt: string;
}

export interface PromptDetail {
  name: string;
  baseVersion: string;
  defaultContent: string;
  forks: PromptFork[];
}

/** ``GET /prompts`` —— 可覆盖的默认值 + 各工作区的分叉状态。 */
export async function fetchPrompts(): Promise<PromptDefault[]> {
  const res = await api.get<{ items: PromptDefault[] }>("/prompts");
  return res.data.items;
}

/** ``GET /prompts/:name`` —— 默认内容 + 该工作区的分叉历史。 */
export async function fetchPromptDetail(name: string): Promise<PromptDetail> {
  const res = await api.get<PromptDetail>(`/prompts/${name}`);
  return res.data;
}

/** ``POST /prompts/:name/forks`` —— 创建分叉（默认同时激活）。 */
export async function createPromptFork(
  name: string,
  body: { content: string; label?: string; activate?: boolean },
): Promise<PromptFork> {
  const res = await api.post<PromptFork>(`/prompts/${name}/forks`, body);
  return res.data;
}

/** ``POST /prompts/forks/:id/activate`` —— 把某个分叉设为激活的覆盖值。 */
export async function activatePromptFork(overrideId: string): Promise<PromptFork> {
  const res = await api.post<PromptFork>(`/prompts/forks/${overrideId}/activate`);
  return res.data;
}

/** ``DELETE /prompts/forks/:id`` —— 删除分叉（若为激活态则回退默认值）。 */
export async function deletePromptFork(overrideId: string): Promise<void> {
  await api.delete(`/prompts/forks/${overrideId}`);
}

// ---------------------------------------------------------------------------
// 提示词 A/B 实验（M5-4）。
// ---------------------------------------------------------------------------

export interface ExperimentVariantStats {
  variant: "A" | "B";
  overrideId?: string | null;
  impressions: number;
  successes: number;
  conversionPct: number;
}

export interface PromptExperiment {
  id: string;
  promptName: string;
  status: string;
  splitPct: number;
  variantA: ExperimentVariantStats;
  variantB: ExperimentVariantStats;
  winner?: "A" | "B" | null;
  createdAt: string;
}

/** ``GET /prompt-experiments`` —— 工作区 A/B 实验及实时统计。 */
export async function fetchPromptExperiments(): Promise<PromptExperiment[]> {
  const res = await api.get<{ items: PromptExperiment[] }>("/prompt-experiments");
  return res.data.items;
}

/** ``POST /prompt-experiments`` —— 启动 A/B 测试（覆盖 id 为 null 表示默认）。 */
export async function createPromptExperiment(body: {
  prompt_name: string;
  variant_a_override_id?: string | null;
  variant_b_override_id?: string | null;
  split_pct?: number;
}): Promise<PromptExperiment> {
  const res = await api.post<PromptExperiment>("/prompt-experiments", body);
  return res.data;
}

/** ``POST /prompt-experiments/:id/stop`` —— 停止实验。 */
export async function stopPromptExperiment(id: string): Promise<PromptExperiment> {
  const res = await api.post<PromptExperiment>(`/prompt-experiments/${id}/stop`);
  return res.data;
}

/** ``POST /prompt-experiments/:id/outcome`` —— 记录某个变体的结果。 */
export async function recordExperimentOutcome(
  id: string,
  body: { variant: "A" | "B"; success: boolean },
): Promise<PromptExperiment> {
  const res = await api.post<PromptExperiment>(`/prompt-experiments/${id}/outcome`, body);
  return res.data;
}

// ---------------------------------------------------------------------------
// Eval 套件 —— 金标准数据集、运行、分数回归看板（M5-2）。
// ---------------------------------------------------------------------------

export interface EvalSuiteInfo {
  suite: string;
  fixtures: number;
}

export interface EvalRunListItem {
  id: string;
  suiteName: string;
  fixturesCount: number;
  passed: number;
  failed: number;
  scorePct: number;
  modelId: string;
  runAt: string;
}

export interface EvalFixtureResult {
  suite: string;
  fixture: string;
  passed: boolean;
  detail: string;
}

export interface EvalRunPublic {
  id: string;
  suiteName: string;
  fixturesCount: number;
  passed: number;
  failed: number;
  modelId: string;
  runAt: string;
  results: EvalFixtureResult[];
}

/** ``GET /eval/fixtures`` —— 每周 CI 打分的随包金标准数据集。 */
export async function fetchEvalFixtures(): Promise<EvalSuiteInfo[]> {
  const res = await api.get<{ items: EvalSuiteInfo[] }>("/eval/fixtures");
  return res.data.items;
}

/** ``GET /eval/runs`` —— 看板用的 eval 运行历史，最新在前。 */
export async function fetchEvalRuns(suite?: string): Promise<EvalRunListItem[]> {
  const res = await api.get<{ items: EvalRunListItem[] }>("/eval/runs", {
    params: suite ? { suite } : undefined,
  });
  return res.data.items;
}

/** ``POST /eval/runs`` —— 运行确定性 eval 套件（ADMIN+）。 */
export async function createEvalRun(suiteName = "default"): Promise<EvalRunPublic> {
  const res = await api.post<EvalRunPublic>("/eval/runs", { suite_name: suiteName });
  return res.data;
}

// ---------------------------------------------------------------------------
// MCP 服务商浏览器（Integrations 页面，M1c 任务 20）。
// ---------------------------------------------------------------------------

/** ``GET /mcp/providers`` 返回的摘要行（每个服务商一条）。 */
export interface McpProviderSummary {
  id: string;
  name: string;
  kind: string;
  transport: string;
  endpoint?: string;
  healthStatus: "ok" | "degraded" | "down" | "unknown";
  lastHealthAt?: string | null;
  isBundled?: boolean;
  tools?: { name: string }[];
}

/**
 * ``GET /mcp/providers/:id`` 返回的详情。工具列表来自 MCP 服务器
 * 自身的发现端点（服务端缓存）。M1c 只做只读展示；
 * “试一试”表单在 M2 落地。
 */
export interface McpProviderTool {
  name: string;
  description?: string;
  argSchema?: Record<string, unknown> | null;
}

export interface McpProviderDetail extends McpProviderSummary {
  tools: McpProviderTool[];
  configJson?: Record<string, unknown>;
  hasSecrets?: boolean;
  isDefaultForTarget?: Record<string, boolean>;
  enabled?: boolean;
}

export type McpTransport = "stdio" | "sse" | "ws";

/** ``POST /mcp/providers`` 的请求体 —— 自定义 MCP 注册（M2-6 / M2-7）。 */
export interface McpProviderWriteBody {
  name: string;
  kind: string;
  endpoint: string;
  transport: McpTransport;
  configJson?: Record<string, unknown>;
  secretsJson?: Record<string, unknown> | string | null;
  isDefaultForTarget?: Record<string, boolean>;
}

/** 向后兼容包封 —— 后端返回 `{ items: [...] }`。 */
interface McpProvidersEnvelope {
  items: McpProviderSummary[];
}

export async function fetchMcpProviders(): Promise<McpProviderSummary[]> {
  const res = await api.get<McpProvidersEnvelope>("/mcp/providers");
  return res.data.items;
}

export async function fetchMcpProvider(id: string): Promise<McpProviderDetail> {
  const res = await api.get<McpProviderDetail>(`/mcp/providers/${id}`);
  return res.data;
}

export async function createMcpProvider(body: McpProviderWriteBody): Promise<McpProviderDetail> {
  const res = await api.post<McpProviderDetail>("/mcp/providers", body);
  return res.data;
}

export async function updateMcpProvider(
  id: string,
  body: Partial<McpProviderWriteBody> & { enabled?: boolean },
): Promise<McpProviderDetail> {
  const res = await api.patch<McpProviderDetail>(`/mcp/providers/${id}`, body);
  return res.data;
}

export async function deleteMcpProvider(id: string): Promise<void> {
  await api.delete(`/mcp/providers/${id}`);
}

/** ``POST /mcp/providers/test-connection`` 的结果 —— 试运行发现（M2-7）。 */
export interface McpProbeResult {
  ok: boolean;
  tools: { name: string; description?: string }[];
  serverVersion?: string | null;
}

export async function testMcpConnection(body: McpProviderWriteBody): Promise<McpProbeResult> {
  const res = await api.post<McpProbeResult>("/mcp/providers/test-connection", body);
  return res.data;
}

/** ``POST /mcp/providers/:id/invoke`` 的结果 —— 临时工具调用（M2-8）。 */
export interface McpInvokeResult {
  ok: boolean;
  output: Record<string, unknown>;
  stdout: string;
  stderr: string;
  durationMs: number;
  error?: string | null;
}

export async function discoverMcpProviderTools(id: string): Promise<McpProviderDetail> {
  const res = await api.post<McpProviderDetail>(`/mcp/providers/${id}/discover`);
  return res.data;
}

export async function invokeMcpTool(
  id: string,
  body: { tool: string; arguments: Record<string, unknown> },
): Promise<McpInvokeResult> {
  const res = await api.post<McpInvokeResult>(`/mcp/providers/${id}/invoke`, body);
  return res.data;
}

/** 一行生效中的 ``target_kind`` -> 服务商路由（M2-9）。 */
export interface McpRoutingRule {
  targetKind: string;
  primary: string;
  fallback?: string | null;
  isOverride: boolean;
}

export type McpRoutingOverrides = Record<string, { primary: string; fallback?: string | null }>;

export async function fetchMcpRouting(): Promise<McpRoutingRule[]> {
  const res = await api.get<{ items: McpRoutingRule[] }>("/mcp/routing");
  return res.data.items;
}

export async function updateMcpRouting(overrides: McpRoutingOverrides): Promise<McpRoutingRule[]> {
  const res = await api.put<{ items: McpRoutingRule[] }>("/mcp/routing", { overrides });
  return res.data.items;
}

// ---------------------------------------------------------------------------
// 工作区 LLM 配置 —— 设置 → LLM（M3-2）。密钥只写：请求
// 发送 `apiKey`，响应只会返回 `apiKeyHint`。
// ---------------------------------------------------------------------------

/** 生效中的 LLM 配置（`GET /workspaces/:id/llm-config`）；密钥已脱敏。 */
export interface LlmConfigPublic {
  id: string;
  provider: string;
  model: string;
  apiKeyHint: string | null;
  config: Record<string, unknown>;
  isActive: boolean;
  status: "not_configured" | "validation_required" | "ready";
  lastValidatedAt: string | null;
  /** 配置的认证方式：粘贴密钥，或用 ChatGPT 登录。 */
  authMethod: "api_key" | "oauth";
  /** 已登录的 ChatGPT 账号（当配置来自 OAuth 登录时）。 */
  oauthAccount: string | null;
}

/** `PUT`/`POST :id/test` 的请求体。`apiKey` 只写不读。 */
export interface LlmConfigWriteBody {
  provider: string;
  model: string;
  apiKey?: string;
  config?: Record<string, unknown>;
}

export interface LlmTestResult {
  ok: boolean;
  latencyMs: number;
  modelEcho?: string | null;
  error?: { code: string; message: string } | null;
}

export interface LlmModel {
  id: string;
  name: string;
  contextWindow?: number;
  maxOutput?: number;
}

export async function fetchLlmConfig(workspaceId: string): Promise<LlmConfigPublic | null> {
  try {
    const res = await api.get<LlmConfigPublic>(`/workspaces/${workspaceId}/llm-config`);
    return res.data;
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

export async function putLlmConfig(
  workspaceId: string,
  body: LlmConfigWriteBody,
): Promise<LlmConfigPublic> {
  const res = await api.put<LlmConfigPublic>(`/workspaces/${workspaceId}/llm-config`, body);
  return res.data;
}

export async function testLlmConfig(
  workspaceId: string,
): Promise<LlmTestResult> {
  const res = await api.post<LlmTestResult>(`/workspaces/${workspaceId}/llm-config/test`);
  return res.data;
}

export async function deleteLlmConfig(workspaceId: string): Promise<void> {
  await api.delete(`/workspaces/${workspaceId}/llm-config`);
}

export async function fetchLlmModels(workspaceId: string, provider: string): Promise<LlmModel[]> {
  const res = await api.get<{ provider: string; models: LlmModel[] }>(
    `/workspaces/${workspaceId}/llm-config/models`,
    { params: { provider } },
  );
  return res.data.models;
}

// ---------------------------------------------------------------------------
// 用 ChatGPT 登录。`auto` 由服务端解析：浏览器重定向需要
// 调用方本机上的 1455 端口，因此远程主机改为
// 拿设备码手工输入。
// ---------------------------------------------------------------------------

export interface ChatGptLoginStart {
  flowId: string;
  mode: "device" | "browser";
  /** 设备码流程：用户输入 `userCode` 的页面。 */
  verificationUrl?: string | null;
  userCode?: string | null;
  /** 浏览器流程：要打开的 OAuth 授权 URL。 */
  authorizeUrl?: string | null;
  intervalS: number;
}

export interface ChatGptLoginStatus {
  status: "pending" | "ready" | "error";
  /** 登录后的账号（`ready` 之后）。 */
  account?: string | null;
  code?: string | null;
  message?: string | null;
}

/** `api_key` 用登录换取平台密钥；`subscription` 保留 token。 */
export type ChatGptCredentialMode = "api_key" | "subscription";

export async function startChatGptLogin(
  workspaceId: string,
  mode: "auto" | "device" | "browser" = "auto",
): Promise<ChatGptLoginStart> {
  const res = await api.post<ChatGptLoginStart>(
    `/workspaces/${workspaceId}/llm-config/chatgpt/login`,
    { mode },
  );
  return res.data;
}

export async function pollChatGptLogin(
  workspaceId: string,
  flowId: string,
): Promise<ChatGptLoginStatus> {
  const res = await api.get<ChatGptLoginStatus>(
    `/workspaces/${workspaceId}/llm-config/chatgpt/login/${flowId}`,
  );
  return res.data;
}

export async function finishChatGptLogin(
  workspaceId: string,
  flowId: string,
  body: { credentialMode: ChatGptCredentialMode; model: string },
): Promise<LlmConfigPublic> {
  const res = await api.post<LlmConfigPublic>(
    `/workspaces/${workspaceId}/llm-config/chatgpt/login/${flowId}/finish`,
    body,
  );
  return res.data;
}

export async function cancelChatGptLogin(workspaceId: string, flowId: string): Promise<void> {
  await api.delete(`/workspaces/${workspaceId}/llm-config/chatgpt/login/${flowId}`);
}

// ---------------------------------------------------------------------------
// 用 Google 登录（设置 → LLM 服务商）。回环重定向只有
// 在点击的人就坐在 API 所在机器上时才落得下来；其他
// 部署方式都会退回到粘贴回调 URL，因为 Google 的设备
// 流程不允许这次登录所需的 cloud-platform 作用域。
// ---------------------------------------------------------------------------

export interface GoogleLoginStart {
  flowId: string;
  mode: "browser" | "paste";
  /** 要打开的 OAuth 同意 URL。 */
  authorizeUrl?: string | null;
  intervalS: number;
}

export interface GoogleLoginStatus {
  status: "pending" | "ready" | "error";
  /** 登录后的账号（`ready` 之后）。 */
  email?: string | null;
  hasRefreshToken?: boolean;
  code?: string | null;
  message?: string | null;
}

export async function startGoogleLogin(
  workspaceId: string,
  mode: "auto" | "browser" | "paste" = "auto",
  /** 拥有自己 OAuth 客户端的 Code Assist 产品，例如 Antigravity。 */
  variant?: "antigravity",
): Promise<GoogleLoginStart> {
  const res = await api.post<GoogleLoginStart>(
    `/workspaces/${workspaceId}/llm-config/google/login`,
    { mode, ...(variant ? { variant } : {}) },
  );
  return res.data;
}

export async function pollGoogleLogin(
  workspaceId: string,
  flowId: string,
): Promise<GoogleLoginStatus> {
  const res = await api.get<GoogleLoginStatus>(
    `/workspaces/${workspaceId}/llm-config/google/login/${flowId}`,
  );
  return res.data;
}

/** 粘贴模式：回传浏览器被重定向到的 URL。 */
export async function submitGoogleCallback(
  workspaceId: string,
  flowId: string,
  callbackUrl: string,
): Promise<GoogleLoginStatus> {
  const res = await api.post<GoogleLoginStatus>(
    `/workspaces/${workspaceId}/llm-config/google/login/${flowId}/callback`,
    { callbackUrl },
  );
  return res.data;
}

/** 一次已批准的 Google 登录花在哪里。两者都能到 Gemini；区别
 *  在于谁付费、以及用户需要提供什么。 */
export type GoogleBackend = "code_assist" | "vertex";

/** 已登录的 Code Assist 账号可调用的模型。读不到时为空。 */
export async function fetchGoogleLoginModels(
  workspaceId: string,
  flowId: string,
): Promise<string[]> {
  const res = await api.get<{ provider: string; models: { id: string }[] }>(
    `/workspaces/${workspaceId}/llm-config/google/login/${flowId}/models`,
  );
  return (res.data.models ?? []).map((m) => m.id).filter(Boolean);
}

export async function finishGoogleLogin(
  workspaceId: string,
  flowId: string,
  body: { model: string; backend: GoogleBackend; gcpProject?: string; gcpLocation?: string },
): Promise<LlmConfigPublic> {
  const res = await api.post<LlmConfigPublic>(
    `/workspaces/${workspaceId}/llm-config/google/login/${flowId}/finish`,
    body,
  );
  return res.data;
}

export interface GoogleProject {
  projectId: string;
  name: string;
}

/** 列表读不到时为空 —— 调用方随后会索要 id。 */
export async function fetchGoogleProjects(
  workspaceId: string,
  flowId: string,
): Promise<GoogleProject[]> {
  const res = await api.get<{ projects: GoogleProject[] }>(
    `/workspaces/${workspaceId}/llm-config/google/login/${flowId}/projects`,
  );
  return res.data.projects ?? [];
}

export async function cancelGoogleLogin(workspaceId: string, flowId: string): Promise<void> {
  await api.delete(`/workspaces/${workspaceId}/llm-config/google/login/${flowId}`);
}

// ---------------------------------------------------------------------------
// 工作区成本追踪（M3-14）—— Insights → Cost。
// ---------------------------------------------------------------------------

export interface ProviderCost {
  provider: string;
  costUsd: number;
  tokensIn: number;
  tokensOut: number;
  sessions: number;
}

export interface WorkspaceCost {
  totalCostUsd: number;
  totalTokensIn: number;
  totalTokensOut: number;
  sessionCount: number;
  windowDays: number;
  byProvider: ProviderCost[];
  byKind: { kind: string; costUsd: number; sessions: number }[];
  budget: {
    dailyCapUsd: number;
    todaySpendUsd: number;
    overBudget: boolean;
    alert: string | null;
  };
}

export async function fetchWorkspaceCost(
  workspaceId: string,
  windowDays = 30,
): Promise<WorkspaceCost> {
  const res = await api.get<WorkspaceCost>(`/workspaces/${workspaceId}/cost`, {
    params: { windowDays },
  });
  return res.data;
}

// ---------------------------------------------------------------------------
// 工作区自主度（M3-15 / M3-16）—— Settings → Automation。
// ---------------------------------------------------------------------------

export type AutonomyLevel = "manual" | "assist" | "semi_auto" | "auto";

/** `GET`/`PUT /workspaces/:id/autonomy` —— 级别 + 覆盖值 + 计算出的生效值。 */
export interface AutonomyState {
  level: AutonomyLevel;
  overrides: Record<string, boolean>;
  effective: Record<string, boolean>;
  llmStatus: "not_configured" | "validation_required" | "ready";
  knownOverrideKeys: string[];
  updatedAt: string | null;
  updatedBy: string | null;
}

export interface AutonomyUpdateBody {
  level: AutonomyLevel;
  overrides: Record<string, boolean>;
  reason?: string;
}

export async function fetchAutonomy(workspaceId: string): Promise<AutonomyState> {
  const res = await api.get<AutonomyState>(`/workspaces/${workspaceId}/autonomy`);
  return res.data;
}

export async function putAutonomy(
  workspaceId: string,
  body: AutonomyUpdateBody,
): Promise<AutonomyState> {
  const res = await api.put<AutonomyState>(`/workspaces/${workspaceId}/autonomy`, body);
  return res.data;
}

// ---------------------------------------------------------------------------
// 公开邀请入驻（M1e）。
// ---------------------------------------------------------------------------

export interface InvitationValidation {
  email: string;
  workspace_name: string;
  role: "ADMIN" | "QA" | "VIEWER";
  expires_at: string;
}

export interface AcceptInviteInput {
  token: string;
  /** 被邀请的地址 —— 必须与邀请匹配（个人链接）。 */
  email: string;
  name: string;
  password: string;
}

export interface AcceptInviteResult {
  ok: boolean;
  /** 为 true 时表示被邀请邮箱已拥有活跃账号：
   * 成员关系已挂上，但调用方需要改用登录。 */
  requires_login: boolean;
}

export async function validateInvitation(token: string): Promise<InvitationValidation> {
  const res = await api.get<InvitationValidation>("/invitations/validate", {
    params: { token },
  });
  return res.data;
}

export async function acceptInvitation(input: AcceptInviteInput): Promise<AcceptInviteResult> {
  const res = await api.post<AcceptInviteResult>("/auth/accept-invite", input);
  return res.data;
}

// ---------------------------------------------------------------------------
// 已认证的 M1e 辅助函数 —— 自助改密、工作区
// 邀请管理（ADMIN+）、成员列表、超级管理员重置用户，
// 以及重置请求审核。
//
// 所有类型都派生自 OpenAPI 生成的 `components["schemas"]`；
// 不用 `as any`。后端对邀请与成员关系共用同一个 `Role` 枚举
//（ADMIN/OWNER/QA/VIEWER）。邀请创建在 UI 层
// 限定为 ADMIN/QA/VIEWER（见 MembersPanel）。
// ---------------------------------------------------------------------------

export type Role = components["schemas"]["Role"];
type ChangePasswordRequest = components["schemas"]["ChangePasswordRequest"];
type InvitationCreateRequest = components["schemas"]["InvitationCreateRequest"];
export type InvitationOut = components["schemas"]["InvitationOut"];
type InvitationListEnvelope = components["schemas"]["InvitationListEnvelope"];
export type WorkspaceMemberPublic = components["schemas"]["WorkspaceMemberPublic"];
type ResetPasswordResponse = components["schemas"]["ResetPasswordResponse"];
export type PasswordResetRequestOut = components["schemas"]["PasswordResetRequestOut"];
type PasswordResetRequestsEnvelope = components["schemas"]["PasswordResetRequestsEnvelope"];
export type InvitationLookupResponse = components["schemas"]["InvitationLookupResponse"];

/**
 * 邀请的派生生命周期状态。`InvitationOut` 只有时间戳、
 * 没有状态字段，因此调用方据此计算徽标。
 */
export type InvitationStatus = "pending" | "accepted" | "revoked" | "declined" | "expired";

export function invitationStatus(inv: InvitationOut): InvitationStatus {
  if (inv.revoked_at) return "revoked";
  if (inv.declined_at) return "declined";
  if (inv.accepted_at) return "accepted";
  const exp = parseUtcDate(inv.expires_at);
  if (exp && exp.getTime() <= Date.now()) return "expired";
  return "pending";
}

/** ``PATCH /users/me/password`` —— 修改当前用户自己的密码。 */
export async function changeOwnPassword(input: ChangePasswordRequest): Promise<void> {
  await api.patch("/users/me/password", input);
}

export async function updateOwnName(
  name: string,
): Promise<components["schemas"]["MeResponse"]> {
  const { data } = await api.patch<components["schemas"]["MeResponse"]>("/auth/me", { name });
  return data;
}

/** ``POST /workspaces/:id/invitations`` —— 创建邀请，返回可复制链接。 */
export async function createInvitation(
  workspaceId: string,
  input: InvitationCreateRequest,
): Promise<InvitationOut> {
  const res = await api.post<InvitationOut>(`/workspaces/${workspaceId}/invitations`, input);
  return res.data;
}

/** ``GET /workspaces/:id/invitations`` —— 待接受/已接受/已撤销/已过期。 */
export async function listInvitations(workspaceId: string): Promise<InvitationOut[]> {
  const res = await api.get<InvitationListEnvelope>(`/workspaces/${workspaceId}/invitations`);
  return res.data.items;
}

/** ``POST /invitations/:id/revoke`` —— 撤销待接受邀请（204）。 */
export async function revokeInvitation(invitationId: string): Promise<void> {
  await api.post(`/invitations/${invitationId}/revoke`);
}

/** ``PATCH /invitations/:id`` —— 修改待接受邀请的角色。 */
export async function updateInvitationRole(
  invitationId: string,
  role: Role,
): Promise<InvitationOut> {
  const res = await api.patch<InvitationOut>(`/invitations/${invitationId}`, { role });
  return res.data;
}

/**
 * ``GET /workspaces/:id/invitations/lookup`` —— 该邮箱是否已有
 * 注册账号？为邀请编辑器的自动补全确认小标签供数
 *（M1e-9）。仅精确匹配；除姓名/是否存在外不返回任何内容。
 */
export async function lookupInviteEmail(
  workspaceId: string,
  email: string,
): Promise<InvitationLookupResponse> {
  const res = await api.get<InvitationLookupResponse>(
    `/workspaces/${workspaceId}/invitations/lookup`,
    { params: { email } },
  );
  return res.data;
}

/** ``POST /invitations/:id/approve`` —— 应用内接受，无需 token/密码步骤。 */
export async function approveInvitation(invitationId: string): Promise<void> {
  await api.post(`/invitations/${invitationId}/approve`);
}

/** ``POST /invitations/:id/decline`` —— 应用内拒绝。 */
export async function declineInvitation(invitationId: string): Promise<void> {
  await api.post(`/invitations/${invitationId}/decline`);
}

// ---------------------------------------------------------------------------
// 测试步骤重排（M1-14）。
// ---------------------------------------------------------------------------

type TestCaseDetail = components["schemas"]["TestCaseDetail"];

/**
 * ``PATCH /test-cases/:id/steps/reorder`` —— 原子化步骤重排。
 * 请求体必须恰好包含每个既有步骤 id 一次。
 */
export async function reorderSteps(
  caseId: string,
  stepIdsInOrder: string[],
): Promise<TestCaseDetail> {
  const res = await api.patch<TestCaseDetail>(`/test-cases/${caseId}/steps/reorder`, {
    stepIdsInOrder,
  });
  return res.data;
}

// ---------------------------------------------------------------------------
// 测试用例批量操作（M1-15b）。
// ---------------------------------------------------------------------------

type BulkUpdateRequest =
  | components["schemas"]["BulkDeleteRequest"]
  | components["schemas"]["BulkMoveToSuiteRequest"]
  | components["schemas"]["BulkSetPriorityRequest"]
  | components["schemas"]["BulkAddTagsRequest"]
  | components["schemas"]["BulkRemoveTagsRequest"]
  | {
      action: "batch_replace_data";
      ids: string[];
      payload: {
        findText: string;
        replaceWith: string;
        targetField?: "all" | "text" | "url";
      };
    }
  | {
      action: "batch_bind_variable";
      ids: string[];
      payload: {
        variableKey: string;
        targetField: "password" | "username" | "url" | "text";
      };
    };
type BulkUpdateResponse = components["schemas"]["BulkUpdateResponse"];

export type { BulkUpdateRequest, BulkUpdateResponse };

/** ``POST /test-cases/bulk-update`` —— 批量删除 / 移动 / 优先级 / 标签。 */
export async function bulkUpdate(body: BulkUpdateRequest): Promise<BulkUpdateResponse> {
  const res = await api.post<BulkUpdateResponse>("/test-cases/bulk-update", body);
  return res.data;
}

/** ``POST /invitations/:id/resend`` —— 轮换 token 与 TTL，返回新链接。 */
export async function resendInvitation(invitationId: string): Promise<InvitationOut> {
  const res = await api.post<InvitationOut>(`/invitations/${invitationId}/resend`);
  return res.data;
}

/** ``GET /workspaces/:id/members`` —— 工作区成员名册。 */
export async function listMembers(workspaceId: string): Promise<WorkspaceMemberPublic[]> {
  const res = await api.get<WorkspaceMemberPublic[]>(`/workspaces/${workspaceId}/members`);
  return res.data;
}

/** ``PATCH /workspaces/:id/members/:userId`` —— 修改成员角色。 */
export async function changeWorkspaceMemberRole(
  workspaceId: string,
  userId: string,
  role: Role,
): Promise<WorkspaceMemberPublic> {
  const res = await api.patch<WorkspaceMemberPublic>(
    `/workspaces/${workspaceId}/members/${userId}`,
    { role },
  );
  return res.data;
}

/** ``DELETE /workspaces/:id/members/:userId`` —— 移除成员或离开工作区。 */
export async function removeWorkspaceMember(
  workspaceId: string,
  userId: string,
): Promise<void> {
  await api.delete(`/workspaces/${workspaceId}/members/${userId}`);
}

/**
 * ``POST /admin/users/:id/reset-password`` —— 一次性临时密码。
 * 后端响应字段是 `temporaryPassword`（camelCase）。
 */
export async function adminResetPassword(userId: string): Promise<ResetPasswordResponse> {
  const res = await api.post<ResetPasswordResponse>(`/admin/users/${userId}/reset-password`);
  return res.data;
}

/**
 * {@link listPasswordResetRequests} 的结果。AES-GCM 未配置时后端返回 `503`
 * 且 `code: "ENCRYPTION_NOT_CONFIGURED"` —— 重置链接
 * 无法解密，因此我们把它当作一种可区分状态暴露出来，
 * 而不是重新抛出原始 `ApiError`。
 */
export type PasswordResetRequestsResult =
  | { encryptionConfigured: true; items: PasswordResetRequestOut[] }
  | { encryptionConfigured: false; items: [] };

/** ``GET /admin/password-reset-requests`` —— 临时的超级管理员审核列表。 */
export async function listPasswordResetRequests(): Promise<PasswordResetRequestsResult> {
  try {
    const res = await api.get<PasswordResetRequestsEnvelope>("/admin/password-reset-requests");
    return { encryptionConfigured: true, items: res.data.items };
  } catch (err) {
    if (err instanceof ApiError && err.status === 503 && err.code === "ENCRYPTION_NOT_CONFIGURED") {
      return { encryptionConfigured: false, items: [] };
    }
    throw err;
  }
}

// ---------------------------------------------------------------------------
// 程序化 API 密钥 —— MCP / SDK / CI 访问（工作区级）。
// ---------------------------------------------------------------------------

export interface ApiKeyItem {
  id: string;
  name: string;
  key_prefix: string;
  /** 完整 token，服务端解密（仅管理员列表）；0043 之前的密钥为 null。 */
  key?: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
}

/** 创建响应 —— 只携带一次明文 `key`。 */
export interface ApiKeyCreated extends ApiKeyItem {
  key: string;
}

function requireWorkspaceId(): string {
  const ws = useActiveWorkspace.getState().workspaceId;
  if (!ws) throw new Error("No active workspace selected");
  return ws;
}

/** ``GET /workspaces/:id/api-keys`` —— 生效中的密钥，从不返回密文。 */
export async function listApiKeys(): Promise<ApiKeyItem[]> {
  const ws = requireWorkspaceId();
  const res = await api.get<{ items: ApiKeyItem[] }>(`/workspaces/${ws}/api-keys`);
  return res.data.items;
}

/** ``POST /workspaces/:id/api-keys`` —— 铸造密钥；明文只返回一次。 */
export async function createApiKey(name: string, expiresInDays?: number): Promise<ApiKeyCreated> {
  const ws = requireWorkspaceId();
  const res = await api.post<ApiKeyCreated>(`/workspaces/${ws}/api-keys`, {
    name,
    expires_in_days: expiresInDays ?? null,
  });
  return res.data;
}

/** ``DELETE /workspaces/:id/api-keys/:keyId`` —— 撤销密钥。 */
export async function revokeApiKey(id: string): Promise<void> {
  const ws = requireWorkspaceId();
  await api.delete(`/workspaces/${ws}/api-keys/${id}`);
}

// ---------------------------------------------------------------------------
// UAT 文档导出 —— 为手选用例集生成品牌化 PDF。
// ---------------------------------------------------------------------------

/**
 * ``POST /projects/:id/exports/uat`` —— 把所选用例渲染成品牌化
 * UAT PDF。返回原始 PDF blob（附件）供客户端下载。
 * ZERO 层：纯文档生成，不涉及 LLM，也没有能力门禁。
 */
export async function exportUatDocument(
  projectId: string,
  body: { case_ids: string[]; title: string; locale: "zh" | "en" },
): Promise<Blob> {
  const res = await api.post(`/projects/${projectId}/exports/uat`, body, {
    responseType: "blob",
  });
  return res.data as Blob;
}
