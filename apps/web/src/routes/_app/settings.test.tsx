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
import { ZERO_CAPS } from "@/test/capabilities";

function meHandler(over: Record<string, unknown> = {}) {
  return http.get("*/api/v1/auth/me", () =>
    HttpResponse.json({
      id: "u_owner",
      email: "2213858962@qq.com",
      name: "Owner",
      avatar_url: null,
      must_change_password: false,
      is_superuser: false,
      memberships: [
        {
          workspace_id: "ws_1",
          role: "OWNER",
          workspace: { id: "ws_1", slug: "example", name: "示例零售" },
        },
      ],
      ...over,
    }),
  );
}

function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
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
  return { router };
}

describe("Settings → Account", () => {
  beforeEach(() => {
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    useCapabilities.setState({ capabilities: ZERO_CAPS, loading: false, error: null });
    server.use(meHandler());
    vi.stubGlobal("location", { pathname: "/settings", assign: vi.fn(), origin: "http://localhost" });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    useActiveWorkspace.setState({ workspaceId: null });
  });

  it("renders the password-change form", async () => {
    renderAt("/settings");
    expect(await screen.findByLabelText(/当前密码/)).toBeInTheDocument();
    expect(screen.getByLabelText(/^新密码$/)).toBeInTheDocument();
    expect(screen.getByLabelText(/确认新密码/)).toBeInTheDocument();
  });

  it("validates the confirmation match before submitting", async () => {
    renderAt("/settings");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/当前密码/), "oldpassword");
    await user.type(screen.getByLabelText(/^新密码$/), "newpassword1");
    await user.type(screen.getByLabelText(/确认新密码/), "different123");
    await user.click(screen.getByTestId("change-password-submit"));
    expect(await screen.findByText(/不一致/)).toBeInTheDocument();
  });

  it("submits a valid password change and shows success", async () => {
    let body: unknown = null;
    server.use(
      http.patch("*/api/v1/users/me/password", async ({ request }) => {
        body = await request.json();
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderAt("/settings");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/当前密码/), "oldpassword");
    await user.type(screen.getByLabelText(/^新密码$/), "newpassword1");
    await user.type(screen.getByLabelText(/确认新密码/), "newpassword1");
    await user.click(screen.getByTestId("change-password-submit"));
    await waitFor(() => {
      expect(body).toEqual({ current_password: "oldpassword", new_password: "newpassword1" });
    });
    expect(await screen.findByText(/密码已修改/)).toBeInTheDocument();
  });

  it("surfaces a wrong-current-password 400 as an error", async () => {
    server.use(
      http.patch("*/api/v1/users/me/password", () =>
        HttpResponse.json({ code: "INVALID_PASSWORD", message: "wrong" }, { status: 400 }),
      ),
    );
    renderAt("/settings");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/当前密码/), "wrongpassword");
    await user.type(screen.getByLabelText(/^新密码$/), "newpassword1");
    await user.type(screen.getByLabelText(/确认新密码/), "newpassword1");
    await user.click(screen.getByTestId("change-password-submit"));
    expect(await screen.findByText(/当前密码不正确/)).toBeInTheDocument();
  });

  it("clears the forced banner and URL when the server confirms the password change", async () => {
    server.use(
      meHandler({ must_change_password: true }),
      http.patch("*/api/v1/users/me/password", () => {
        server.use(meHandler({ must_change_password: false }));
        return new HttpResponse(null, { status: 204 });
      }),
    );
    const { router } = renderAt("/dashboard");
    const user = userEvent.setup();
    expect(await screen.findByTestId("force-password-banner")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/当前密码/), "temporary");
    await user.type(screen.getByLabelText(/^新密码$/), "replacement");
    await user.type(screen.getByLabelText(/确认新密码/), "replacement");
    await user.click(screen.getByTestId("change-password-submit"));
    expect(await screen.findByText(/密码已修改/)).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByTestId("force-password-banner")).not.toBeInTheDocument();
      expect(router.state.location.href).toBe("/settings");
    });
  });

  it("keeps forced changes on the account form even with another tab in the URL", async () => {
    server.use(meHandler({ must_change_password: true }));
    renderAt("/settings?tab=api-keys");
    expect(await screen.findByTestId("force-password-banner")).toBeInTheDocument();
    expect(screen.getByTestId("change-password-submit")).toBeInTheDocument();
    expect(screen.queryByTestId("api-key-name-input")).not.toBeInTheDocument();
  });

  it("switches out of a deep-linked tab and follows browser history", async () => {
    const { router } = renderAt("/settings?tab=api-keys");
    const user = userEvent.setup();
    expect(await screen.findByTestId("api-key-name-input")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "账号" }));
    expect(await screen.findByTestId("change-password-submit")).toBeInTheDocument();
    expect(router.state.location.href).toBe("/settings");
    router.history.back();
    expect(await screen.findByTestId("api-key-name-input")).toBeInTheDocument();
    router.history.forward();
    expect(await screen.findByTestId("change-password-submit")).toBeInTheDocument();
  });

  it("falls back to the account form for an unavailable settings tab", async () => {
    renderAt("/settings?tab=not-a-tab");
    expect(await screen.findByTestId("change-password-submit")).toBeInTheDocument();
  });

  it("shows the force-password banner when must_change_password is set", async () => {
    server.use(meHandler({ must_change_password: true }));
    renderAt("/settings?force_password=1");
    expect(await screen.findByTestId("force-password-banner")).toBeInTheDocument();
  });
});

describe("Settings → Permissions & Tabs", () => {
  beforeEach(() => {
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    useCapabilities.setState({ capabilities: ZERO_CAPS, loading: false, error: null });
    vi.stubGlobal("location", { pathname: "/settings", assign: vi.fn(), origin: "http://localhost" });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    useActiveWorkspace.setState({ workspaceId: null });
  });

  it("shows the API Keys tab for QA role while hiding Members tab", async () => {
    server.use(
      meHandler({
        memberships: [
          {
            workspace_id: "ws_1",
            role: "QA",
            workspace: { id: "ws_1", slug: "example", name: "示例零售" },
          },
        ],
      }),
    );
    renderAt("/settings");

    expect(await screen.findByRole("tab", { name: "API 密钥" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "成员" })).not.toBeInTheDocument();
  });
});
