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
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  Topbar as Navigation,
  type TopbarProps as NavigationProps,
} from "@/components/shell/Topbar";
import i18n from "@/i18n";
import { server } from "@/mocks/server";

/**
 * 把 Navigation 挂载到最小的内存态 TanStack Router 中，以便 `<Link>`
 * 子元素解析完成。不使用真实路由树 —— 我们只需要几个
 * 匹配路径，以便测试要求时 `activeProps` 能触发。
 */
async function renderNavigation(
  initialPath: string,
  props: NavigationProps = {},
): Promise<ReturnType<typeof render>> {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const rootRoute = createRootRoute({
    component: () => (
      <div className="flex">
        <Navigation workspaceName="Workspace" activeWorkspaceId="ws1" {...props} />
        <Outlet />
      </div>
    ),
  });

  const pages = [
    "/dashboard",
    "/inbox",
    "/cases",
    "/runs",
    "/defects",
    "/analytics",
    "/trace",
    "/integrations",
    "/docs",
    "/settings",
    "/admin",
  ];
  const children = pages.map((p) =>
    createRoute({
      getParentRoute: () => rootRoute,
      path: p,
      component: () => <div data-testid={`page-${p}`}>{p}</div>,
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

  // 等待导航（以及整棵树的其他部分）真正渲染完成。
  await waitFor(() => {
    expect(result.container.querySelector("[data-testid='topbar']")).not.toBeNull();
  });

  return result;
}

describe("<Navigation>", () => {
  const initialLanguage = i18n.language;
  beforeEach(async () => {
    localStorage.clear();
    await i18n.changeLanguage("zh");
  });
  afterEach(async () => {
    cleanup();
    await i18n.changeLanguage(initialLanguage);
  });

  it("shows the five primary destinations without a persistent sidebar", async () => {
    await renderNavigation("/dashboard");
    expect(screen.queryByRole("complementary")).toBeNull();
    for (const label of ["概览", "测试用例", "测试执行", "缺陷", "分析"]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(screen.queryByTestId("nav-docs")).toBeNull();
    await userEvent.click(screen.getByTestId("topbar-more"));
    for (const label of ["收件箱", "可追溯性", "集成", "文档", "设置"]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
  });

  it("exposes all pages from the compact menu and closes after navigation", async () => {
    await renderNavigation("/dashboard");
    const user = userEvent.setup();
    await user.click(screen.getByTestId("topbar-more"));
    for (const slug of ["dashboard", "test-cases", "test-runs", "defects", "analytics"]) {
      expect(screen.getByTestId("mobile-nav-" + slug)).toHaveAttribute("href");
    }
    await user.click(screen.getByTestId("mobile-nav-defects"));
    expect(await screen.findByTestId("page-/defects")).toBeInTheDocument();
    expect(screen.queryByTestId("nav-docs")).toBeNull();
  });

  it("uses English navigation labels and marks the active destination", async () => {
    await i18n.changeLanguage("en");
    await renderNavigation("/runs");
    expect(screen.getByTestId("nav-test-runs")).toHaveAttribute("data-status", "active");
    expect(screen.getByTestId("nav-dashboard")).not.toHaveAttribute("data-status", "active");
    await userEvent.click(screen.getByTestId("topbar-more"));
    for (const [slug, label] of Object.entries({
      dashboard: "Overview",
      inbox: "Inbox",
      "test-cases": "Test Cases",
      "test-runs": "Test Runs",
      defects: "Defects",
      analytics: "Analytics",
      trace: "Traceability",
      integrations: "Integrations",
      docs: "Docs",
      settings: "Settings",
    })) {
      const item = screen.getByTestId("nav-" + slug);
      expect(item).toHaveTextContent(label);
      expect(item).toHaveAttribute("aria-label", label);
    }
  });

  it("opens a real account and workspace picker, never a demo account", async () => {
    const onSelectWorkspace = vi.fn();
    const onCreateWorkspace = vi.fn();
    await renderNavigation("/dashboard", {
      userName: "Grace Li",
      userRole: "QA",
      activeWorkspaceId: "one",
      workspaces: [
        { id: "one", name: "Current team" },
        { id: "two", name: "Other team" },
      ],
      onSelectWorkspace,
      onCreateWorkspace,
    });
    expect(screen.getByTestId("shell-brand")).toHaveTextContent("divine");
    const user = userEvent.setup();
    const picker = screen.getByTestId("workspace-picker");
    expect(picker).toHaveTextContent("GL");
    await user.click(picker);
    expect(screen.getByTestId("user-avatar-link")).toHaveAttribute("href", "/profile");
    expect(screen.getByTestId("user-settings-link")).toHaveAttribute("href", "/settings");
    expect(screen.getByTestId("user-logout-button")).toBeEnabled();
    expect(screen.getByTestId("user-role-pill")).toHaveTextContent("QA");
    await user.click(screen.getByText("Other team"));
    expect(onSelectWorkspace).toHaveBeenCalledWith("two");
    await user.click(picker);
    await user.click(screen.getByTestId("workspace-picker-create"));
    expect(onCreateWorkspace).toHaveBeenCalledOnce();
  });

  it("shows the notification preview and marks genuine unread activity", async () => {
    await renderNavigation("/dashboard", { unreadCount: 5, activeRunsCount: 2 });
    const bell = screen.getByTestId("sidebar-bell");
    expect(bell).toHaveAttribute("aria-haspopup", "dialog");
    await userEvent.click(bell);
    expect(await screen.findByTestId("notification-open-inbox")).toHaveAttribute("href", "/inbox");
    await userEvent.keyboard("{Escape}");
    expect(screen.getByTestId("sidebar-bell-unread")).toBeInTheDocument();
    expect(screen.getByTestId("nav-test-runs-live-dot")).toBeInTheDocument();
    await userEvent.click(screen.getByTestId("topbar-more"));
    expect(screen.getByTestId("nav-inbox-badge")).toHaveTextContent("5");
  });

  it("omits unread and live indicators without data", async () => {
    await renderNavigation("/dashboard");
    await userEvent.click(screen.getByTestId("topbar-more"));
    expect(screen.queryByTestId("sidebar-bell-unread")).toBeNull();
    expect(screen.queryByTestId("nav-test-runs-live-dot")).toBeNull();
    expect(screen.queryByTestId("nav-inbox-badge")).toBeNull();
  });

  it.each([
    ["OWNER", false, true],
    ["ADMIN", false, true],
    ["QA", true, false],
    ["VIEWER", false, false],
  ] as const)("preserves access for %s (superuser: %s)", async (role, superuser, evaluate) => {
    await renderNavigation("/dashboard", { userRole: role, isSuperuser: superuser });
    await userEvent.click(screen.getByTestId("topbar-more"));
    expect(Boolean(screen.queryByTestId("nav-admin"))).toBe(superuser);
    expect(Boolean(screen.queryByTestId("nav-eval"))).toBe(evaluate);
    expect(screen.getByTestId("nav-settings")).toHaveAttribute("href", "/settings");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("nav-settings")).toBeNull();
  });

  it("passes canManage=false to ProjectPicker when userRole is QA", async () => {
    server.use(
      http.get("*/api/v1/projects", () =>
        HttpResponse.json({
          items: [
            {
              id: "prj_1",
              name: "Demo Project",
              slug: "demo-project",
            },
          ],
          meta: { next_cursor: null, limit: 20 },
        }),
      ),
    );
    await renderNavigation("/dashboard", { userRole: "QA" });
    const trigger = await screen.findByTestId("project-picker");
    expect(trigger).toBeInTheDocument();
    await userEvent.click(trigger);
    await waitFor(() => {
      expect(screen.getByTestId("project-picker-list")).toBeInTheDocument();
      expect(screen.queryByTestId("project-picker-create")).toBeNull();
      expect(screen.queryByTestId("project-picker-action-bar")).toBeNull();
    });
  });

  it("passes canManage=true to ProjectPicker when userRole is Owner", async () => {
    server.use(
      http.get("*/api/v1/projects", () =>
        HttpResponse.json({
          items: [
            {
              id: "prj_1",
              name: "Demo Project",
              slug: "demo-project",
            },
          ],
          meta: { next_cursor: null, limit: 20 },
        }),
      ),
    );
    await renderNavigation("/dashboard", { userRole: "Owner" });
    const trigger = await screen.findByTestId("project-picker");
    const user = userEvent.setup();
    expect(trigger).toBeInTheDocument();
    await user.click(trigger);
    await waitFor(() => {
      expect(screen.getByTestId("project-picker-create")).toBeInTheDocument();
      expect(screen.getByTestId("project-picker-action-bar")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("project-picker-create"));
    expect(await screen.findByTestId("create-project-dialog")).toBeInTheDocument();
  });
});
