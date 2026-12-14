import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  Outlet,
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from "@tanstack/react-router";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { Topbar } from "@/components/shell/Topbar";
import i18n from "@/i18n";
import { useAiPanel } from "@/stores/use-ai-panel";
import { useCapabilities, type Capabilities } from "@/stores/use-capabilities";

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

const CLOUD_CAPS: Capabilities = {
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

async function renderTopbar(initialPath: string): Promise<ReturnType<typeof render>> {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const rootRoute = createRootRoute({
    component: () => (
      <div>
        <Topbar />
        <Outlet />
      </div>
    ),
  });

  const targets = [
    { path: "/dashboard", title: "Dashboard" },
    { path: "/cases", title: "Test Cases" },
    { path: "/runs", title: "Test Runs" },
    { path: "/defects", title: "Defects" },
    { path: "/analytics", title: "Analytics" },
    { path: "/trace", title: "Traceability" },
    { path: "/integrations", title: "Integrations" },
    { path: "/docs", title: "Documents" },
    { path: "/inbox", title: "Inbox" },
  ];
  const children = targets.map((t) =>
    createRoute({
      getParentRoute: () => rootRoute,
      path: t.path,
      component: () => <div data-testid={`page-${t.path}`}>{t.title}</div>,
      staticData: { title: t.title },
    }),
  );
  const routeTree = rootRoute.addChildren(children);

  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  });

  const result = render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  await waitFor(() => {
    expect(result.container.querySelector("[data-testid='topbar']")).not.toBeNull();
  });
  return result;
}

describe("<Topbar>", () => {
  const startupLanguage = i18n.language;
  beforeEach(() => {
    act(() => {
      useCapabilities.setState({ capabilities: ZERO_CAPS, loading: false, error: null });
      useAiPanel.setState({ isOpen: true });
    });
  });
  afterEach(async () => {
    cleanup();
    await i18n.changeLanguage(startupLanguage);
    act(() => {
      useCapabilities.setState({ capabilities: null, loading: true, error: null });
      useAiPanel.setState({ isOpen: true });
    });
    localStorage.removeItem("divine.aiPanelOpen");
  });

  it.each([
    ["zh", "LLM 未连接"],
    ["en", "LLM disconnected"],
  ])("renders the LLM status badge slot in %s", async (locale, label) => {
    const initialLanguage = i18n.language;
    try {
      await i18n.changeLanguage(locale);
      await renderTopbar("/dashboard");
      await userEvent.click(screen.getByTestId("topbar-more"));
      expect(screen.getByTestId("llm-status-badge")).toHaveTextContent(label);
    } finally {
      cleanup();
      await i18n.changeLanguage(initialLanguage);
    }
  });

  it.each([
    ["zh", "帮助与文档"],
    ["en", "Help and documentation"],
  ])("labels the help icon in %s", async (lang, label) => {
    await i18n.changeLanguage(lang);
    await renderTopbar("/dashboard");
    const user = userEvent.setup();
    await user.click(screen.getByTestId("topbar-more"));
    await user.hover(screen.getByTestId("topbar-help-link"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(label);
  });

  it("labels the theme toggle with the theme it switches to", async () => {
    await renderTopbar("/dashboard");
    const user = userEvent.setup();
    await user.click(screen.getByTestId("topbar-more"));
    await user.hover(screen.getByTestId("theme-toggle"));
    const tip = await screen.findByRole("tooltip");
    expect(tip.textContent).toMatch(/切换到(浅色|深色)主题/);
  });

  it("reflects current route title in breadcrumbs", async () => {
    await renderTopbar("/runs");
    const crumbs = await screen.findByTestId("topbar-breadcrumbs");
    expect(crumbs).toHaveTextContent("Test Runs");
  });

  it("renders breadcrumbs for a different route after mount", async () => {
    await renderTopbar("/analytics");
    const crumbs = screen.getByTestId("topbar-breadcrumbs");
    expect(crumbs).toHaveTextContent("Analytics");
  });

  it("replaces the disabled stub with access to working destinations", async () => {
    await renderTopbar("/dashboard");
    expect(screen.queryByTestId("topbar-new-button")).toBeNull();
    expect(screen.getByTestId("nav-test-cases")).toHaveAttribute("href", "/cases");
  });

  describe("localized command palette", () => {
    const initialLanguage = i18n.language;
    beforeEach(async () => {
      await i18n.changeLanguage("zh");
    });
    afterEach(async () => {
      cleanup();
      await i18n.changeLanguage(initialLanguage);
    });

    it("opens the command palette on ⌘K keydown", async () => {
      await renderTopbar("/dashboard");
      // shadcn CommandDialog 只在打开时挂载对话框内容。
      expect(screen.queryByPlaceholderText(/输入命令或搜索/)).toBeNull();

      // userEvent.keyboard 会让事件走 JSDOM 的输入管线
      // （而非直接 dispatchEvent），以便全局 keydown 监听器能观察到
      // 构造正确的 KeyboardEvent，而不与 act() 刷新竞态。修复了一个
      // 合成事件在监听器挂载之前落地的偶发失败
      // 当该测试在整个测试集内运行时。
      const user = userEvent.setup();
      await user.keyboard("{Meta>}k{/Meta}");

      expect(await screen.findByPlaceholderText(/输入命令或搜索/)).toBeInTheDocument();
    });

    it("opens the command palette on Ctrl+K keydown", async () => {
      await renderTopbar("/dashboard");
      const user = userEvent.setup();
      await user.keyboard("{Control>}k{/Control}");
      expect(await screen.findByPlaceholderText(/输入命令或搜索/)).toBeInTheDocument();
    });

    it("opens the command palette when the search trigger is clicked", async () => {
      await renderTopbar("/dashboard");
      const trigger = screen.getByTestId("topbar-search-trigger");
      await userEvent.click(trigger);
      expect(await screen.findByPlaceholderText(/输入命令或搜索/)).toBeInTheDocument();
    });

    it("lists all 9 navigation commands inside the palette", async () => {
      await renderTopbar("/dashboard");
      await userEvent.click(screen.getByTestId("topbar-search-trigger"));
      await screen.findByPlaceholderText(/输入命令或搜索/);
      const list = screen.getByTestId("topbar-command-list");
      const labels = [
        "前往仪表盘",
        "前往测试用例",
        "前往测试执行",
        "前往缺陷",
        "前往分析",
        "前往可追溯性",
        "前往集成",
        "前往文档",
        "前往收件箱",
      ];
      for (const label of labels) {
        expect(list).toHaveTextContent(label);
      }
    });

    it("lists all 9 navigation commands in English", async () => {
      await i18n.changeLanguage("en");
      await renderTopbar("/dashboard");
      await userEvent.click(screen.getByTestId("topbar-search-trigger"));
      await screen.findByPlaceholderText("Type a command or search…");
      const list = screen.getByTestId("topbar-command-list");
      for (const label of [
        "Dashboard",
        "Test Cases",
        "Test Runs",
        "Defects",
        "Analytics",
        "Traceability",
        "Integrations",
        "Docs",
        "Inbox",
      ]) {
        expect(list).toHaveTextContent(`Go to ${label}`);
      }
    });
  });

  it("does not render assistant toggle button in ZERO tier", async () => {
    await renderTopbar("/dashboard");
    await userEvent.click(screen.getByTestId("topbar-more"));
    expect(screen.queryByTestId("topbar-ai-panel-toggle")).toBeNull();
  });

  it.each([
    ["zh", "收起 AI 对话"],
    ["en", "Close AI chat"],
  ])("opens and closes the available assistant in %s", async (lang, label) => {
    await i18n.changeLanguage(lang);
    act(() => {
      useCapabilities.setState({ capabilities: CLOUD_CAPS, loading: false, error: null });
    });
    await renderTopbar("/dashboard");

    await userEvent.click(screen.getByTestId("topbar-more"));
    const toggleBtn = screen.getByTestId("topbar-ai-panel-toggle");
    expect(toggleBtn).toBeInTheDocument();
    expect(toggleBtn).toHaveAttribute("aria-label", label);

    await userEvent.click(toggleBtn);
    expect(useAiPanel.getState().isOpen).toBe(false);

    await userEvent.click(screen.getByTestId("topbar-more"));
    await userEvent.click(screen.getByTestId("topbar-ai-panel-toggle"));
    expect(useAiPanel.getState().isOpen).toBe(true);
  });

  it("toggles assistant open state on ⌘J keydown", async () => {
    act(() => {
      useCapabilities.setState({ capabilities: CLOUD_CAPS, loading: false, error: null });
    });
    await renderTopbar("/dashboard");

    expect(useAiPanel.getState().isOpen).toBe(true);
    const user = userEvent.setup();
    await user.keyboard("{Meta>}j{/Meta}");
    expect(useAiPanel.getState().isOpen).toBe(false);

    await user.keyboard("{Meta>}j{/Meta}");
    expect(useAiPanel.getState().isOpen).toBe(true);
  });

  it("toggles assistant open state on ⌘Shift+L keydown", async () => {
    act(() => {
      useCapabilities.setState({ capabilities: CLOUD_CAPS, loading: false, error: null });
    });
    await renderTopbar("/dashboard");

    expect(useAiPanel.getState().isOpen).toBe(true);
    const user = userEvent.setup();
    await user.keyboard("{Meta>}{Shift>}l{/Shift}{/Meta}");
    expect(useAiPanel.getState().isOpen).toBe(false);

    await user.keyboard("{Meta>}{Shift>}l{/Shift}{/Meta}");
    expect(useAiPanel.getState().isOpen).toBe(true);
  });

  it("toggles assistant open state on Ctrl+J keydown", async () => {
    act(() => {
      useCapabilities.setState({ capabilities: CLOUD_CAPS, loading: false, error: null });
    });
    await renderTopbar("/dashboard");

    expect(useAiPanel.getState().isOpen).toBe(true);
    const user = userEvent.setup();
    await user.keyboard("{Control>}j{/Control}");
    expect(useAiPanel.getState().isOpen).toBe(false);
  });
});
