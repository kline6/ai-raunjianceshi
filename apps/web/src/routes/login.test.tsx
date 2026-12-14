import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRouter } from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { type Capabilities, useCapabilities } from "@/stores/use-capabilities";

function makeRouter(initialPath: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [initialPath] }),
    context: { queryClient },
  });
}

function renderLogin(initialPath = "/login"): { queryClient: QueryClient } {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: [initialPath] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return { queryClient };
}

/**
 * 直接种入 capabilities store，以便 Google 按钮的可见性
 * 确定性。（登录路由也会懒加载 capabilities，但种入
 * 避免在 Google 流程中打桩 `window.fetch` 时出现拉取竞态。）
 */
function mockOAuth(enabled: boolean): void {
  const caps: Capabilities = {
    llm: { status: "not_configured", provider: null, model: null, base_url: null, is_test_provider: false },
    embeddings: { enabled: false, backend: "none", model: null, dim: null },
    features: {
      manual_tcm: true,
      deterministic_runner: true,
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
    auth: { google_oauth_enabled: enabled },
    version: "0.5.0",
    build: null,
  };
  // 种入 store 并覆盖 MSW 的 `/capabilities` 处理函数，使登录
  // 路由的懒加载（它会运行，是因为 store 可能已被重置为
  // 被另一个测试置为 null）仍解析出相同的 auth 配置，而不是
  // 默认夹具（其中没有 `auth` 段）。
  useCapabilities.setState({ capabilities: caps, loading: false, error: null });
  server.use(http.get("*/capabilities", () => HttpResponse.json(caps)));
}

describe("<LoginRoute>", () => {
  beforeEach(() => {
    // 在测试之间重置全局 capabilities store，以便 OAuth 可见性是
    // 由每个测试自己的 mock 驱动，而不是上一个测试的拉取。
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
    vi.stubGlobal("location", {
      pathname: "/login",
      assign: vi.fn(),
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders email/password login first", async () => {
    renderLogin();
    expect(await screen.findByRole("textbox", { name: /邮箱/ })).toBeInTheDocument();
    expect(screen.getByLabelText(/密码/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^登录$/ })).toBeInTheDocument();
  });

  it("renders the Google button only when OAuth is configured", async () => {
    mockOAuth(true);
    renderLogin();
    expect(await screen.findByRole("button", { name: /使用 Google 登录/ })).toBeInTheDocument();
  });

  it("hides the Google button when OAuth is not configured", async () => {
    mockOAuth(false);
    renderLogin();
    await screen.findByRole("textbox", { name: /邮箱/ });
    expect(screen.queryByRole("button", { name: /使用 Google 登录/ })).not.toBeInTheDocument();
  });

  it("hides the Google button while capabilities are still loading", async () => {
    // store 由 beforeEach 留空。默认 `/capabilities` 夹具中没有
    // `auth` 段，因此懒加载完成后按钮仍然隐藏。
    renderLogin();
    await screen.findByRole("textbox", { name: /邮箱/ });
    expect(screen.queryByRole("button", { name: /使用 Google 登录/ })).not.toBeInTheDocument();
  });

  it("posts form-encoded credentials to cookie login and redirects to dashboard", async () => {
    const fetchSpy = vi.fn((_url: string, _init?: RequestInit) =>
      Promise.resolve(new Response(null, { status: 204 })),
    );
    vi.stubGlobal("fetch", fetchSpy);

    renderLogin();

    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: /邮箱/ }), "zhangmin@example.test");
    await user.type(screen.getByLabelText(/密码/), "correct horse");
    await user.click(screen.getByRole("button", { name: /^登录$/ }));

    await waitFor(() => {
      expect(fetchSpy).toHaveBeenCalledWith(
        "/auth/cookie/login",
        expect.objectContaining({
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
        }),
      );
    });
    const body = fetchSpy.mock.calls[0]?.[1]?.body;
    expect(body).toBeInstanceOf(URLSearchParams);
    expect((body as URLSearchParams).get("username")).toBe("zhangmin@example.test");
    expect((body as URLSearchParams).get("password")).toBe("correct horse");
    expect(window.location.assign).toHaveBeenCalledWith("/dashboard");
  });

  it("uses `next` search param after password login", async () => {
    const fetchSpy = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal("fetch", fetchSpy);

    renderLogin("/login?next=%2Fcases");

    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: /邮箱/ }), "zhangmin@example.test");
    await user.type(screen.getByLabelText(/密码/), "correct horse");
    await user.click(screen.getByRole("button", { name: /^登录$/ }));

    await waitFor(() => {
      expect(window.location.assign).toHaveBeenCalledWith("/cases");
    });
  });

  it("renders a friendly error when password login fails", async () => {
    const fetchSpy = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ detail: "LOGIN_BAD_CREDENTIALS" }), {
          status: 400,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchSpy);

    renderLogin();

    const user = userEvent.setup();
    await user.type(await screen.findByRole("textbox", { name: /邮箱/ }), "zhangmin@example.test");
    await user.type(screen.getByLabelText(/密码/), "wrong");
    await user.click(screen.getByRole("button", { name: /^登录$/ }));

    expect(await screen.findByText(/邮箱或密码/)).toBeInTheDocument();
    expect(window.location.assign).not.toHaveBeenCalled();
  });

  it("fetches authorize endpoint and assigns returned URL on click", async () => {
    mockOAuth(true);
    const authorizeUrl = "https://accounts.google.com/o/oauth2/v2/auth?client_id=abc";
    const fetchSpy = vi.fn((url: string) => {
      // capabilities 的拉取走 axios（不是 window.fetch）；唯一
      // 这里 window.fetch 的调用方是 Google 授权点击。
      if (typeof url === "string" && url.includes("/auth/google/authorize")) {
        return Promise.resolve(
          new Response(JSON.stringify({ authorization_url: authorizeUrl }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    vi.stubGlobal("fetch", fetchSpy);

    renderLogin();

    const btn = await screen.findByRole("button", { name: /使用 Google 登录/ });
    await userEvent.click(btn);

    await waitFor(() => {
      expect(window.location.assign).toHaveBeenCalledWith(authorizeUrl);
    });
    const calledUrl = fetchSpy.mock.calls.find((c) =>
      String(c[0]).includes("/auth/google/authorize"),
    )?.[0];
    // 后端把 OAuth 路由挂在应用根路径下，而不是 /api/v1 下。
    expect(calledUrl).toContain("/auth/google/authorize");
    expect(calledUrl).not.toContain("/api/v1/auth/google/authorize");
    expect(calledUrl).toContain("next=%2Fdashboard");
  });

  it("uses `next` search param as the redirect target", async () => {
    mockOAuth(true);
    const fetchSpy = vi.fn((url: string) => {
      if (typeof url === "string" && url.includes("/auth/google/authorize")) {
        return Promise.resolve(
          new Response(JSON.stringify({ authorization_url: "https://x.test/" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(new Response(null, { status: 204 }));
    });
    vi.stubGlobal("fetch", fetchSpy);

    renderLogin("/login?next=%2Fcases");

    const btn = await screen.findByRole("button", { name: /使用 Google 登录/ });
    await userEvent.click(btn);

    await waitFor(() => {
      const calledUrl = fetchSpy.mock.calls.find((c) =>
        String(c[0]).includes("/auth/google/authorize"),
      )?.[0];
      expect(calledUrl).toContain("next=%2Fcases");
    });
  });

  // 冒烟检查：路由树能构建，且路由器能渲染这个
  // 公开路由，而不触发认证处理函数。
  it("route tree resolves without invoking /auth/me on /login", async () => {
    let authHit = false;
    server.use(
      http.get("*/api/v1/auth/me", () => {
        authHit = true;
        return HttpResponse.json({}, { status: 401 });
      }),
    );

    const router = makeRouter("/login");
    expect(router).toBeDefined();
    renderLogin("/login");
    await screen.findByRole("textbox", { name: /邮箱/ });
    expect(authHit).toBe(false);
  });

  it("displays removed reason banner when ?reason=removed", async () => {
    renderLogin("/login?reason=removed");
    const banner = await screen.findByTestId("login-reason-banner");
    expect(banner).toBeInTheDocument();
    expect(banner).toHaveTextContent("Your access to the workspace was revoked by an administrator.");
  });

  it("displays left reason banner when ?reason=left", async () => {
    renderLogin("/login?reason=left");
    const banner = await screen.findByTestId("login-reason-banner");
    expect(banner).toBeInTheDocument();
    expect(banner).toHaveTextContent("You have left the workspace.");
  });
});
