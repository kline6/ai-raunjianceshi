import { create } from "zustand";

import { api } from "@/lib/api-client";

export type LlmStatus = "not_configured" | "validation_required" | "ready";
export type AutonomyLevel = "manual" | "assist" | "semi_auto" | "auto";

export interface LLMInfo {
  status: LlmStatus;
  provider: string | null;
  model: string | null;
  base_url: string | null;
  is_test_provider: boolean;
}

export interface EmbeddingsInfo {
  enabled: boolean;
  backend: string;
  model: string | null;
  dim: number | null;
}

export interface McpProviderInfo {
  id: string;
  name: string;
  kind: string;
  health: string;
  isDefault: boolean;
}

/**
 * 后端 `/capabilities` 端点返回的 13 个能力标志。
 * 对应 `packages/shared/.../schemas/capabilities.py` 里的 `FeaturesSection`
 *（CAPABILITY_TIERS.md § 10）。
 */
export interface CapabilityFeatures {
  manual_tcm: boolean;
  deterministic_runner: boolean;
  deterministic_generator_openapi: boolean;
  deterministic_generator_recorder: boolean;
  deterministic_generator_crawler: boolean;
  ai_generation: boolean;
  ai_execution_agentic: boolean;
  ai_diagnose: boolean;
  ai_conversation: boolean;
  semantic_search: boolean;
  fts_search: boolean;
  auto_defect_filing_ai: boolean;
  auto_defect_filing_rule: boolean;
}

export interface AuthInfo {
  /** 服务端是否配置了 Google OAuth（M1e）。 */
  google_oauth_enabled: boolean;
}

export interface Capabilities {
  llm: LLMInfo;
  embeddings: EmbeddingsInfo;
  features: CapabilityFeatures;
  autonomy: { available: AutonomyLevel[]; default: AutonomyLevel };
  /**
   * 可选的认证元数据。当前后端的 `/capabilities` 响应还不包含这一段，
   * 因此运行时 `auth` 缺席，Google 登录按钮保持隐藏
   *（安全的默认值 —— 绝不硬编码为开启）。
   * 一旦后端输出 `auth.google_oauth_enabled`，按钮就会自动出现，
   * 前端无需改动。
   */
  auth?: AuthInfo;
  mcpProviders?: McpProviderInfo[];
  version: string;
  build?: string | null;
}

/**
 * `useFeatureEnabled` 与 `<Gated>` 认识的功能键。
 *
 * 直连键与 `Capabilities.features.*` 一一对应。派生键由其他字段
 * 计算得出：
 *   - `ai_panel`         = 任一 AI 功能开启（ai_generation || ai_conversation）
 *   - `autonomy_assist`  = 当前级别为 assist 或更高
 *   - `autonomy_semi_auto` = 当前级别为 semi-auto 或更高
 *   - `autonomy_auto`    = 当前级别为 auto
 */
export type FeatureKey =
  | keyof CapabilityFeatures
  | "ai_panel"
  | "autonomy_assist"
  | "autonomy_semi_auto"
  | "autonomy_auto";

interface CapabilitiesState {
  capabilities: Capabilities | null;
  loading: boolean;
  error: string | null;
  fetch: () => Promise<void>;
  setCapabilities: (c: Capabilities) => void;
}

export const useCapabilities = create<CapabilitiesState>((set) => ({
  capabilities: null,
  loading: true,
  error: null,
  fetch: async () => {
    set({ loading: true, error: null });
    try {
      // 后端把 `/capabilities` 挂在应用根路径上，而**不是**放在
      // `/api/v1` 下。共享 axios 客户端用的是 `baseURL: ".../api/v1"`，因此
      // 这一次调用把 `baseURL` 覆盖为空，以逃出该前缀。
      const response = await api.get<Capabilities>("/capabilities", { baseURL: "" });
      const data = response.data as unknown;
      // 守卫：若 Vite 代理配置错误，SPA 回退可能返回
      // `index.html`（一个字符串），或 mock fixture 返回残缺的响应体。
      // 拒绝任何不像能力快照的东西，使失败表现为可见的错误状态，
      // 而不是下游
      // “Cannot read properties of undefined” 崩溃（状态 UI / Gated）。
      if (!data || typeof data !== "object" || !("llm" in data)) {
        throw new Error(
          "Invalid capabilities response (expected JSON object with an `llm` field)",
        );
      }
      set({ capabilities: data as Capabilities, loading: false });
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to load capabilities";
      set({ error: message, loading: false });
    }
  },
  setCapabilities: (c) => set({ capabilities: c, loading: false, error: null }),
}));
