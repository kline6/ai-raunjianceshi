import { act } from "react";

import { useCapabilities, type Capabilities } from "@/stores/use-capabilities";

/**
 * 未配置 LLM —— 安全的默认值。代理相关界面塌缩为空状态，
 * AI 自动动作被禁用。
 */
export const ZERO_CAPS: Capabilities = {
  llm: {
    status: "not_configured",
    provider: null,
    model: null,
    base_url: null,
    is_test_provider: false,
  },
  embeddings: { enabled: false, backend: "none", model: null, dim: null },
  features: {
    manual_tcm: true,
    deterministic_runner: false,
    deterministic_generator_openapi: true,
    deterministic_generator_recorder: false,
    deterministic_generator_crawler: false,
    ai_generation: false,
    ai_execution_agentic: false,
    ai_diagnose: false,
    ai_conversation: false,
    semantic_search: false,
    fts_search: true,
    auto_defect_filing_ai: false,
    auto_defect_filing_rule: true,
  },
  autonomy: { available: ["manual"], default: "manual" },
  mcpProviders: [],
  version: "1.0.0",
};

/**
 * 已通过校验、且所有 AI 功能都开启的 LLM。
 */
export const CLOUD_CAPS: Capabilities = {
  llm: {
    status: "ready",
    provider: "anthropic",
    model: "claude-opus-4-7",
    base_url: null,
    is_test_provider: false,
  },
  embeddings: { enabled: true, backend: "openai", model: "text-embedding-3-small", dim: 1536 },
  features: {
    manual_tcm: true,
    deterministic_runner: true,
    deterministic_generator_openapi: true,
    deterministic_generator_recorder: true,
    deterministic_generator_crawler: true,
    ai_generation: true,
    ai_execution_agentic: true,
    ai_diagnose: true,
    ai_conversation: true,
    semantic_search: true,
    fts_search: true,
    auto_defect_filing_ai: true,
    auto_defect_filing_rule: true,
  },
  autonomy: { available: ["manual", "assist", "semi_auto", "auto"], default: "assist" },
  mcpProviders: [
    {
      id: "playwright-mcp",
      name: "Playwright MCP",
      kind: "FE_WEB",
      health: "healthy",
      isDefault: true,
    },
  ],
  version: "1.0.0",
};

/**
 * 在 `act()` 块内同步播种能力 store。
 * 在 `beforeEach` 里使用，确保 `<Gated>` 在渲染断言之前已解析完毕。
 */
export function setCaps(caps: Capabilities): void {
  act(() => {
    useCapabilities.setState({ capabilities: caps, loading: false, error: null });
  });
}

/** 把 store 重置为初始（拉取前）状态。 */
export function resetCaps(): void {
  act(() => {
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
  });
}
