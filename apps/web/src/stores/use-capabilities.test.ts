import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api-client";
import { server } from "@/mocks/server";
import { useCapabilities, type Capabilities } from "@/stores/use-capabilities";

function resetStore(): void {
  useCapabilities.setState({
    capabilities: null,
    loading: true,
    error: null,
  });
}

const ZERO_PAYLOAD: Capabilities = {
  llm: { status: "not_configured", provider: null, model: null, base_url: null, is_test_provider: false },
  embeddings: { enabled: false, backend: "none", model: null, dim: null },
  features: {
    manual_tcm: true,
    deterministic_runner: true,
    deterministic_generator_openapi: true,
    deterministic_generator_recorder: true,
    deterministic_generator_crawler: true,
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

describe("useCapabilities", () => {
  beforeEach(() => {
    resetStore();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("populates store with an unconfigured LLM payload on success", async () => {
    vi.spyOn(api, "get").mockResolvedValueOnce({ data: ZERO_PAYLOAD } as never);

    await useCapabilities.getState().fetch();

    const state = useCapabilities.getState();
    expect(state.loading).toBe(false);
    expect(state.error).toBeNull();
    expect(state.capabilities?.llm.status).toBe("not_configured");
    expect(state.capabilities?.features.ai_generation).toBe(false);
    expect(state.capabilities?.features.manual_tcm).toBe(true);
    expect(state.capabilities?.autonomy.default).toBe("manual");
  });

  it("records error message on failure", async () => {
    vi.spyOn(api, "get").mockRejectedValueOnce(new Error("network down"));

    await useCapabilities.getState().fetch();

    const state = useCapabilities.getState();
    expect(state.capabilities).toBeNull();
    expect(state.loading).toBe(false);
    expect(state.error).toBe("network down");
  });

  it("escapes the /api/v1 baseURL prefix when fetching /capabilities", async () => {
    // 应用根路径上的 MSW handler（没有 /api/v1 前缀）。如果 store
    // 忘了覆盖 baseURL，请求就会被发到
    //   http://localhost/api/v1/capabilities
    // 那里没有 handler，会 404 或抛错。
    server.use(
      http.get("http://localhost/capabilities", () => HttpResponse.json(ZERO_PAYLOAD)),
    );

    await useCapabilities.getState().fetch();

    const state = useCapabilities.getState();
    expect(state.error).toBeNull();
    expect(state.capabilities?.llm.status).toBe("not_configured");
  });

  it("setCapabilities updates store directly without fetch", () => {
    useCapabilities.getState().setCapabilities(ZERO_PAYLOAD);
    const state = useCapabilities.getState();
    expect(state.capabilities?.llm.status).toBe("not_configured");
    expect(state.loading).toBe(false);
    expect(state.error).toBeNull();
  });

  it("rejects malformed response (missing llm field)", async () => {
    // 回归用例：当 Vite 开发代理没有把 /capabilities 路由到
    // 后端时，SPA 回退可能返回 index.html，或有残缺的 fixture
    // 缺少字段。store 绝不能用垃圾形状做水合 —— 它应当
    // 暴露可见错误，使下游消费者不会崩。
    server.use(
      http.get("http://localhost/capabilities", () => HttpResponse.json({ foo: "bar" })),
    );

    await useCapabilities.getState().fetch();

    const state = useCapabilities.getState();
    expect(state.capabilities).toBeNull();
    expect(state.loading).toBe(false);
    expect(state.error).toBeTruthy();
    expect(state.error).toMatch(/Invalid capabilities response/i);
  });
});
