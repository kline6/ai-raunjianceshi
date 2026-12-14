import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRouter } from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useCapabilities } from "@/stores/use-capabilities";
import type * as AuthSession from "@/lib/auth-session";
import { setWsTransport } from "@/lib/ws-client";
import { MockWs } from "@/test/mock-ws";

const mockLogoutAndRedirect = vi.fn();
vi.mock("@/lib/auth-session", async () => {
  const actual = await vi.importActual<typeof AuthSession>("@/lib/auth-session");
  return {
    ...actual,
    logoutAndRedirect: (...args: unknown[]) => mockLogoutAndRedirect(...args),
  };
});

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

describe("<_app> route guard", () => {
  beforeEach(() => {
    // 重置跨测试的全局 store，以便上一个测试种入的 workspace /
    // capabilities 不会泄漏到这个（zustand store 是模块级的）。
    useActiveWorkspace.setState({ workspaceId: null });
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
    // axios api-client 拦截器会在 401 时调用 window.location.assign；
    // 打桩它，使测试不导航 jsdom 窗口本身（我们要
    // 以断言路由级重定向，而不是拦截器的）。
    vi.stubGlobal("location", {
      pathname: "/dashboard",
      assign: vi.fn(),
      origin: "http://localhost",
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("redirects to /login when /auth/me returns 401", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({ code: "UNAUTHORIZED", message: "nope" }, { status: 401 }),
      ),
    );

    const { router } = renderAt("/dashboard");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    // 搜索应携带 `next`，以便登录后能把用户弹回。
    expect(router.state.location.search).toMatchObject({ next: "/dashboard" });
  });

  it("renders the protected child when /auth/me returns 200", async () => {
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

    const { router } = renderAt("/dashboard");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    // 零工作区的用户不会被弹回 /login（守卫会跳过
    // 工作区作用域的 /projects 拉取）；受保护外壳渲染，而
    // 创建流程会自动打开，使他们能从 UI 里完成引导。
    const createWorkspace = await screen.findByTestId("zero-workspace-create");
    expect(screen.queryByTestId("create-workspace-dialog")).not.toBeInTheDocument();
    await userEvent.click(createWorkspace);
    expect(await screen.findByTestId("create-workspace-dialog")).toBeInTheDocument();
  });

  it("clears a stale workspaceId for a zero-membership user instead of bouncing to /login", async () => {
    // 回归：`useActiveWorkspace` 是 localStorage 持久化的，因此一个过期的
    // 来自已吊销成员身份（或共享浏览器上另一个账号）的 id
    // 浏览器）可跨会话存活。零成员身份的用户访问这个
    // 守卫带着那个陈旧 id 此前把它留了下来，`/projects` 拉取
    // 对其返回了 403，于是兜底路由把整个受保护外壳弹回
    // 到 /login —— 即使仅有 `WORKSPACE_INVITE` 的访客（M1e-9）必须
    // 能在零成员身份下到达 /inbox。
    useActiveWorkspace.setState({ workspaceId: "stale-foreign-ws" });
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
      http.get("*/api/v1/projects", () =>
        HttpResponse.json({ code: "FORBIDDEN", message: "not a member" }, { status: 403 }),
      ),
    );

    const { router } = renderAt("/dashboard");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
    expect(await screen.findByTestId("zero-workspace-create")).toBeInTheDocument();
    expect(useActiveWorkspace.getState().workspaceId).toBeNull();
  });

  it("redirects on network failure (no response)", async () => {
    server.use(http.get("*/api/v1/auth/me", () => HttpResponse.error()));

    const { router } = renderAt("/dashboard");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
  });

  it("redirects to /settings?force_password=1 when must_change_password is set", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          id: "u_reset",
          email: "2213858962@qq.com",
          name: "Reset User",
          avatar_url: null,
          must_change_password: true,
          is_superuser: false,
          memberships: [],
        }),
      ),
    );

    const { router } = renderAt("/dashboard");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings");
    });
    expect(router.state.location.search).toMatchObject({ force_password: "1" });
  });

  it("does NOT bounce a must_change_password user already on /settings", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          id: "u_reset",
          email: "2213858962@qq.com",
          name: "Reset User",
          avatar_url: null,
          must_change_password: true,
          is_superuser: false,
          memberships: [],
        }),
      ),
    );

    const { router } = renderAt("/settings");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/settings");
    });
  });
});

describe("<index> redirect", () => {
  beforeEach(() => {
    vi.stubGlobal("location", {
      pathname: "/",
      assign: vi.fn(),
      origin: "http://localhost",
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("redirects / → /dashboard (then through _app guard)", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: null,
          avatar_url: null,
          memberships: [],
        }),
      ),
    );

    const { router } = renderAt("/");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/dashboard");
    });
  });
});

describe("<_app> workspace fallback and real-time events", () => {
  let mockWs: MockWs;
  let restoreWs: () => void;

  beforeEach(() => {
    mockLogoutAndRedirect.mockReset();
    mockWs = new MockWs();
    restoreWs = setWsTransport(mockWs);
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
    vi.stubGlobal("location", {
      pathname: "/dashboard",
      assign: vi.fn(),
      origin: "http://localhost",
    });
  });

  afterEach(() => {
    restoreWs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    useActiveWorkspace.setState({ workspaceId: null });
  });

  it("switches to the next workspace without calling logoutAndRedirect when remaining workspaces > 0", async () => {
    let callCount = 0;
    server.use(
      http.get("*/api/v1/auth/me", () => {
        callCount += 1;
        if (callCount === 1) {
          return HttpResponse.json({
            id: "u_demo",
            email: "2213858962@qq.com",
            name: "Demo",
            avatar_url: null,
            memberships: [
              { workspace_id: "ws_1", role: "MEMBER", workspace: { id: "ws_1", name: "Workspace 1" } },
              { workspace_id: "ws_2", role: "MEMBER", workspace: { id: "ws_2", name: "Workspace 2" } },
            ],
          });
        }
        return HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: "Demo",
          avatar_url: null,
          memberships: [
            { workspace_id: "ws_2", role: "MEMBER", workspace: { id: "ws_2", name: "Workspace 2" } },
          ],
        });
      }),
      http.get("*/api/v1/workspaces/ws_1/projects", () => HttpResponse.json([])),
      http.get("*/api/v1/workspaces/ws_2/projects", () => HttpResponse.json([])),
    );

    renderAt("/dashboard");

    await waitFor(() => {
      expect(useActiveWorkspace.getState().workspaceId).toBe("ws_1");
    });

    // 模拟 WS 事件：用户被移出 ws_1
    mockWs.emit({
      topic: "workspace:ws_1",
      event: "workspace.member.removed",
      data: { userId: "u_demo", workspaceId: "ws_1", workspaceName: "Workspace 1" },
    });

    await waitFor(() => {
      expect(useActiveWorkspace.getState().workspaceId).toBe("ws_2");
    });

    expect(mockLogoutAndRedirect).not.toHaveBeenCalled();
    expect(window.location.assign).toHaveBeenCalledWith("/dashboard");
  });

  it("calls logoutAndRedirect('removed') when 0 workspaces remain", async () => {
    let callCount = 0;
    server.use(
      http.get("*/api/v1/auth/me", () => {
        callCount += 1;
        if (callCount === 1) {
          return HttpResponse.json({
            id: "u_demo",
            email: "2213858962@qq.com",
            name: "Demo",
            avatar_url: null,
            memberships: [
              { workspace_id: "ws_1", role: "MEMBER", workspace: { id: "ws_1", name: "Workspace 1" } },
            ],
          });
        }
        return HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: "Demo",
          avatar_url: null,
          memberships: [],
        });
      }),
      http.get("*/api/v1/workspaces/ws_1/projects", () => HttpResponse.json([])),
    );

    renderAt("/dashboard");

    await waitFor(() => {
      expect(useActiveWorkspace.getState().workspaceId).toBe("ws_1");
    });

    mockWs.emit({
      topic: "workspace:ws_1",
      event: "workspace.member.removed",
      data: { userId: "u_demo", workspaceId: "ws_1" },
    });

    await waitFor(() => {
      expect(mockLogoutAndRedirect).toHaveBeenCalledWith("removed");
    });
  });

  it("handles divine:workspace_membership_revoked custom event through fallback flow", async () => {
    let callCount = 0;
    server.use(
      http.get("*/api/v1/auth/me", () => {
        callCount += 1;
        if (callCount === 1) {
          return HttpResponse.json({
            id: "u_demo",
            email: "2213858962@qq.com",
            name: "Demo",
            avatar_url: null,
            memberships: [
              { workspace_id: "ws_1", role: "MEMBER", workspace: { id: "ws_1", name: "Workspace 1" } },
              { workspace_id: "ws_2", role: "MEMBER", workspace: { id: "ws_2", name: "Workspace 2" } },
            ],
          });
        }
        return HttpResponse.json({
          id: "u_demo",
          email: "2213858962@qq.com",
          name: "Demo",
          avatar_url: null,
          memberships: [
            { workspace_id: "ws_2", role: "MEMBER", workspace: { id: "ws_2", name: "Workspace 2" } },
          ],
        });
      }),
      http.get("*/api/v1/workspaces/ws_1/projects", () => HttpResponse.json([])),
      http.get("*/api/v1/workspaces/ws_2/projects", () => HttpResponse.json([])),
    );

    renderAt("/dashboard");

    await waitFor(() => {
      expect(useActiveWorkspace.getState().workspaceId).toBe("ws_1");
    });

    window.dispatchEvent(
      new CustomEvent("divine:workspace_membership_revoked", {
        detail: { workspaceId: "ws_1" },
      }),
    );

    await waitFor(() => {
      expect(useActiveWorkspace.getState().workspaceId).toBe("ws_2");
    });

    expect(mockLogoutAndRedirect).not.toHaveBeenCalled();
  });
});
