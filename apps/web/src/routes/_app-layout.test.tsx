import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRouter } from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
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

function renderAt(path: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [path] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { router, queryClient };
}

function setCaps(caps: Capabilities): void {
  act(() => {
    useCapabilities.setState({ capabilities: caps, loading: false, error: null });
  });
}

/** 针对 `/capabilities` 的 MSW 覆盖 —— 根布局在挂载时会启动一次拉取
 *  否则它会用默认 ZERO 夹具覆盖 store。 */
function mockCaps(caps: Capabilities): void {
  server.use(http.get("*/capabilities", () => HttpResponse.json(caps)));
}

describe("<_app> layout shell", () => {
  beforeEach(() => {
    localStorage.removeItem("divine.aiPanelOpen");
    localStorage.removeItem("divine.agentPanelCollapsed");
    localStorage.removeItem('divine.inbox.seen:["u_demo",null]');
    vi.stubGlobal("location", {
      pathname: "/dashboard",
      assign: vi.fn(),
      origin: "http://localhost",
    });
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: "Demo",
          avatar_url: null,
          memberships: [],
        }),
      ),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    act(() => {
      useCapabilities.setState({ capabilities: null, loading: true, error: null });
      useAiPanel.setState({ isOpen: true });
    });
  });

  it("renders full-width top navigation without reserving a sidebar", async () => {
    server.use(
      http.get("*/api/v1/inbox", () => HttpResponse.json({
        items: [{
          id: "invite-shell", kind: "WORKSPACE_INVITE", title: "New workspace invitation",
          body: "A real inbox card", createdAt: "2026-12-13T08:00:00Z", status: "unread",
        }],
        unreadCount: 1,
      })),
    );
    mockCaps(CLOUD_CAPS);
    setCaps(CLOUD_CAPS);
    renderAt("/dashboard");
    expect(await screen.findByTestId("shell-nav")).toBeInTheDocument();
    expect(screen.queryByTestId("sidebar")).toBeNull();
    expect(screen.getByTestId("topbar")).toBeInTheDocument();
    expect(await screen.findByTestId("sidebar-bell-unread")).toBeInTheDocument();
    expect(screen.queryByTestId("ai-panel")).toBeNull();
  });

  it("opens notifications without leaving the current route, retries a failed request, and links to Inbox", async () => {
    let fail = true;
    let requestCount = 0;
    server.use(
      http.get("*/api/v1/inbox", () => {
        requestCount += 1;
        return fail
          ? HttpResponse.json({ message: "Unavailable" }, { status: 500 })
          : HttpResponse.json({ items: [], unreadCount: 0 });
      }),
    );
    mockCaps(ZERO_CAPS);
    setCaps(ZERO_CAPS);
    const { router } = renderAt("/dashboard");
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("sidebar-bell"));
    expect(await screen.findByTestId("notification-preview")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/dashboard");
    const retry = await screen.findByTestId("notification-retry");
    expect(requestCount).toBeGreaterThan(0);
    fail = false;
    await user.click(retry);
    expect(await screen.findByTestId("notification-empty")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("notification-preview")).not.toBeInTheDocument();
    expect(screen.getByTestId("sidebar-bell")).toHaveFocus();
    await user.keyboard("{Enter}");
    await user.click(await screen.findByTestId("notification-open-inbox"));
    expect(await screen.findByTestId("inbox-screen")).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/inbox");
    expect(screen.queryByTestId("notification-preview")).not.toBeInTheDocument();
  });

  it("opens an invite for a user who has not joined a workspace without marking the invite resolved", async () => {
    const item = {
      id: "invite-no-membership",
      kind: "WORKSPACE_INVITE",
      title: "Join our QA workspace",
      body: "An existing account invitation.",
      createdAt: "2026-12-13T09:00:00Z",
      status: "unread",
    };
    let release!: () => void;
    const ready = new Promise<void>((resolve) => { release = resolve; });
    server.use(http.get("*/api/v1/inbox", async () => {
      await ready;
      return HttpResponse.json({ items: [item], unreadCount: 1 });
    }));
    mockCaps(ZERO_CAPS);
    setCaps(ZERO_CAPS);

    const { router } = renderAt("/dashboard");
    const user = userEvent.setup();
    await user.click(await screen.findByTestId("sidebar-bell"));
    expect(await screen.findByTestId("notification-loading")).toBeInTheDocument();
    release();
    expect(await screen.findByTestId("sidebar-bell-unread")).toBeInTheDocument();
    await user.click(await screen.findByRole("link", { name: item.title }));
    const card = await screen.findByTestId("inbox-card");
    expect(router.state.location.pathname).toBe("/inbox");
    expect(router.state.location.search).toEqual({ notification: item.id });
    expect(card).toHaveFocus();
    expect(card).toHaveAttribute("data-read", "true");
    expect(screen.getByTestId("inbox-invite-approve")).toBeEnabled();
    expect(screen.getByTestId("inbox-invite-decline")).toBeEnabled();
  });

  it("marks actual unread notifications on this device and keeps newly arrived items unread", async () => {
    const existing = {
      id: "run:bell-run-old",
      kind: "MANUAL_RUN_FAIL",
      title: "Failed run from the previous request",
      body: "One failing step",
      ref: "R-1201",
      createdAt: "2026-12-13T09:00:00Z",
      status: "unread",
    };
    const incoming = {
      ...existing, id: "run:bell-run-new", title: "Newly failed run", ref: "R-1202",
    };
    let items = [existing];
    server.use(http.get("*/api/v1/inbox", () =>
      HttpResponse.json({ items, unreadCount: items.length }),
    ));
    mockCaps(ZERO_CAPS);
    setCaps(ZERO_CAPS);
    const { queryClient } = renderAt("/dashboard");
    const user = userEvent.setup();
    expect(await screen.findByTestId("sidebar-bell-unread")).toBeInTheDocument();
    await user.click(screen.getByTestId("sidebar-bell"));
    const existingLink = await screen.findByRole("link", { name: existing.title });
    expect(existingLink).toHaveAttribute("href", "/runs/R-1201");
    await user.click(screen.getByTestId("notification-mark-read"));
    expect(screen.queryByTestId("sidebar-bell-unread")).not.toBeInTheDocument();

    items = [incoming, existing];
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: ["inbox"] });
    });
    expect(await screen.findByTestId("sidebar-bell-unread")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: incoming.title })).toHaveAttribute("href", "/runs/R-1202");
    await user.click(screen.getByTestId("notification-open-inbox"));
    expect(await screen.findByTestId("inbox-unread")).toBeInTheDocument();
    const cards = await screen.findAllByTestId("inbox-card");
    expect(cards.map((card) => card.getAttribute("data-read"))).toEqual(["false", "true"]);
  });

  it("collapses the AI rail in ZERO tier (no AiPanel rendered)", async () => {
    mockCaps(ZERO_CAPS);
    setCaps(ZERO_CAPS);
    const { router } = renderAt("/dashboard");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    const shell = await screen.findByTestId("app-shell");
    await waitFor(() => {
      // 弹性外壳：不预留 AI 侧栏轨道，因此 ZERO 层级只渲染
      // 没有面板 —— 也没有空列。
      expect(shell.className).toContain("flex");
    });
    expect(screen.queryByTestId("ai-panel")).toBeNull();
  });

  it("renders the opened AI conversation as an overlay, not a reserved column", async () => {
    act(() => {
      useAiPanel.getState().setOpen(true);
    });
    mockCaps(CLOUD_CAPS);
    setCaps(CLOUD_CAPS);
    const { router } = renderAt("/dashboard");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    await screen.findByTestId("app-shell");
    const panel = await screen.findByTestId("ai-panel");
    expect(panel).toBeInTheDocument();
    expect(panel.className).toContain("fixed");
    expect(panel.className).toContain("w-[380px]");
    expect(panel).toHaveStyle({ width: "380px" });
  });

  it("reserves no rail when AI conversation is closed", async () => {
    mockCaps(CLOUD_CAPS);
    setCaps(CLOUD_CAPS);
    act(() => {
      useAiPanel.setState({ isOpen: false });
    });
    const { router } = renderAt("/dashboard");
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    await screen.findByTestId("app-shell");
    expect(screen.queryByTestId("ai-panel")).toBeNull();
    expect(screen.queryByTestId("ai-panel-collapsed")).toBeNull();
  });
});
