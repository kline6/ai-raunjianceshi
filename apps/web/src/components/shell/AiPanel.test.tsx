import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AiPanel } from "@/components/shell/AiPanel";
import { fetchLlmModels } from "@/lib/api-client";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useAiPanel } from "@/stores/use-ai-panel";
import { useCapabilities, type Capabilities } from "@/stores/use-capabilities";

vi.mock("@/lib/api-client", () => ({ fetchLlmModels: vi.fn() }));

const ZERO_CAPS: Capabilities = {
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

const CLOUD_ASSIST_CAPS: Capabilities = {
  llm: {
    status: "ready",
    provider: "anthropic",
    model: "claude-sonnet-4-5",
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
  mcpProviders: [],
  version: "1.0.0",
};

function setCaps(caps: Capabilities): void {
  act(() => {
    useCapabilities.setState({ capabilities: caps, loading: false, error: null });
  });
}

describe("<AiPanel>", () => {
  beforeEach(() => {
    act(() => {
      useCapabilities.setState({ capabilities: null, loading: true, error: null });
      useAiPanel.setState({ isOpen: true });
    });
  });
  afterEach(() => {
    act(() => {
      useCapabilities.setState({ capabilities: null, loading: true, error: null });
      useActiveWorkspace.setState({ workspaceId: null });
      useAiPanel.setState({ isOpen: true });
    });
    localStorage.removeItem("divine.agentModel");
    localStorage.removeItem("divine.aiPanelOpen");
    localStorage.removeItem("divine.aiPanelWidth");
    localStorage.removeItem("divine.agentPanelCollapsed");
    vi.mocked(fetchLlmModels).mockReset();
  });

  it("renders nothing in ZERO tier (ai_conversation disabled)", () => {
    setCaps(ZERO_CAPS);
    const { container } = render(<AiPanel />);
    expect(container.textContent).toBe("");
    expect(screen.queryByTestId("ai-panel")).toBeNull();
  });

  it("renders the panel in CLOUD tier with provider + model + autonomy subtitle", () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);
    expect(screen.getByTestId("ai-panel")).toBeInTheDocument();
    expect(screen.getByText("Divine AI 代理")).toBeInTheDocument();
    expect(screen.getByTestId("ai-panel-subtitle")).toHaveTextContent(
      "Anthropic:claude-sonnet-4-5 · assist",
    );
  });

  it("renders the empty-thread agent greeting", () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);
    expect(screen.getByTestId("ai-panel-thread")).toHaveTextContent(/也可以让我修改某个测试用例/);
  });

  it("renders an enabled composer (send gated until input typed)", () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);
    const input = screen.getByTestId("ai-panel-composer-input");
    expect(input).not.toBeDisabled();
    expect(input).toHaveAttribute("placeholder", "向代理提问…");
    // 在用户输入内容之前，发送按钮保持禁用。
    expect(screen.getByTestId("ai-panel-send")).toBeDisabled();
  });

  it("renders nothing while capabilities are still loading", () => {
    // beforeEach 已设置 capabilities=null；什么都不做。
    const { container } = render(<AiPanel />);
    expect(container.textContent).toBe("");
  });

  it("offers the provider's models and remembers the pick", async () => {
    vi.mocked(fetchLlmModels).mockResolvedValue([
      { id: "claude-sonnet-4-5" },
      { id: "claude-haiku-4-5" },
    ] as Awaited<ReturnType<typeof fetchLlmModels>>);
    localStorage.removeItem("divine.agentModel");
    act(() => {
      useActiveWorkspace.setState({ workspaceId: "ws_1" });
    });
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);

    const picker = await screen.findByTestId("ai-panel-model");
    expect(picker).toHaveValue("claude-sonnet-4-5");

    await userEvent.selectOptions(picker, "claude-haiku-4-5");
    expect(localStorage.getItem("divine.agentModel")).toBe("claude-haiku-4-5");
  });

  it("keeps the plain subtitle when the provider has no model catalog", async () => {
    vi.mocked(fetchLlmModels).mockResolvedValue([]);
    act(() => {
      useActiveWorkspace.setState({ workspaceId: "ws_1" });
    });
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);
    await waitFor(() => expect(fetchLlmModels).toHaveBeenCalled());
    expect(screen.getByTestId("ai-panel-subtitle")).toHaveTextContent(
      "Anthropic:claude-sonnet-4-5 · assist",
    );
    expect(screen.queryByTestId("ai-panel-model")).toBeNull();
  });

  it("toggles auto-approve and surfaces the warning", async () => {
    setCaps(CLOUD_ASSIST_CAPS);
    localStorage.removeItem("divine.agentAutoApprove");
    render(<AiPanel />);
    const toggle = screen.getByTestId("ai-panel-autoapprove");
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByTestId("ai-panel-autoapprove-warning")).toBeNull();

    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("ai-panel-autoapprove-warning")).toBeInTheDocument();
    expect(localStorage.getItem("divine.agentAutoApprove")).toBe("1");
  });

  it("preserves composer input draft when collapsed and re-expanded", async () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);

    const input = screen.getByTestId("ai-panel-composer-input");
    await userEvent.type(input, "draft message to agent");
    expect(input).toHaveValue("draft message to agent");

    const collapseBtn = screen.getByTestId("ai-panel-collapse");
    await userEvent.click(collapseBtn);

    expect(screen.queryByTestId("ai-panel")).toBeNull();
    const expandBtn = screen.getByTestId("ai-panel-expand");
    expect(expandBtn).toBeInTheDocument();

    await userEvent.click(expandBtn);

    const restoredInput = screen.getByTestId("ai-panel-composer-input");
    expect(restoredInput).toHaveValue("draft message to agent");
  });

  it("supports resizing via keyboard arrow keys on separator", async () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);

    const separator = screen.getByRole("separator", { name: /调整 AI 面板宽度/ });
    expect(separator).toBeInTheDocument();

    // ArrowLeft 把右侧面板加宽 +20px（从 380 到 400）
    fireEvent.keyDown(separator, { key: "ArrowLeft" });
    const panel = screen.getByTestId("ai-panel");
    expect(panel).toHaveStyle({ width: "400px" });
    expect(localStorage.getItem("divine.aiPanelWidth")).toBe("400");

    // ArrowRight 把右侧面板收窄 -20px（从 400 到 380）
    fireEvent.keyDown(separator, { key: "ArrowRight" });
    expect(panel).toHaveStyle({ width: "380px" });
    expect(localStorage.getItem("divine.aiPanelWidth")).toBe("380");
  });

  it("collapses via header button and ⌘J/Ctrl+J, syncing divine.agentPanelCollapsed", async () => {
    setCaps(CLOUD_ASSIST_CAPS);
    const { unmount } = render(<AiPanel />);

    const headerCollapse = screen.getByTestId("ai-panel-collapse");
    expect(headerCollapse).toBeInTheDocument();

    await userEvent.click(headerCollapse);
    expect(screen.queryByTestId("ai-panel")).toBeNull();
    expect(screen.getByTestId("ai-panel-collapsed")).toBeInTheDocument();
    expect(screen.getByTestId("ai-panel-expand")).toBeInTheDocument();
    expect(localStorage.getItem("divine.agentPanelCollapsed")).toBe("1");

    await userEvent.keyboard("{Meta>}j{/Meta}");
    expect(screen.getByTestId("ai-panel")).toBeInTheDocument();
    expect(localStorage.getItem("divine.agentPanelCollapsed")).toBe("0");

    await userEvent.keyboard("{Control>}j{/Control}");
    expect(screen.queryByTestId("ai-panel")).toBeNull();
    expect(screen.getByTestId("ai-panel-collapsed")).toBeInTheDocument();

    unmount();
    render(<AiPanel />);
    expect(screen.getByTestId("ai-panel-collapsed")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("ai-panel-expand"));
    expect(screen.getByTestId("ai-panel")).toBeInTheDocument();
  });

  it("restores custom panel width from localStorage", () => {
    localStorage.setItem("divine.aiPanelWidth", "520");
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);

    const panel = screen.getByTestId("ai-panel");
    expect(panel).toHaveStyle({ width: "520px" });
  });

  it("leaves ⌘J alone while typing in a field", async () => {
    setCaps(CLOUD_ASSIST_CAPS);
    render(<AiPanel />);

    await userEvent.click(screen.getByTestId("ai-panel-composer-input"));
    await userEvent.keyboard("{Meta>}j{/Meta}");

    expect(screen.getByTestId("ai-panel")).toBeInTheDocument();
  });
});
