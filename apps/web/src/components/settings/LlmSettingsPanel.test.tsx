import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LlmSettingsPanel } from "@/components/settings/LlmSettingsPanel";
import { server } from "@/mocks/server";

function renderPanel(canWrite = true) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <LlmSettingsPanel workspaceId="ws_1" canWrite={canWrite} />
    </QueryClientProvider>,
  );
}

describe("LlmSettingsPanel", () => {
  beforeEach(() => {
    // jsdom 没有真实浏览器弹窗。只核对目标 URL。
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    server.use(
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/:flow/models", () =>
        HttpResponse.json({ provider: "google-codeassist", models: [] }),
      ),
    );
    return () => open.mockRestore();
  });

  it("shows the empty state when no config is set", async () => {
    renderPanel();
    expect(await screen.findByTestId("llm-none")).toBeInTheDocument();
  });

  it("hides the write form for non-admins", async () => {
    renderPanel(false);
    await screen.findByTestId("llm-none");
    expect(screen.queryByTestId("llm-save")).not.toBeInTheDocument();
  });

  it("saves a provider and clears the key input", async () => {
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.type(screen.getByLabelText(/模型/), "claude-sonnet-4-5");
    await user.type(screen.getByLabelText(/API 密钥/), "sk-secret-123456");
    await user.click(screen.getByTestId("llm-save"));
    await waitFor(() => {
      expect(screen.getByLabelText(/API 密钥/)).toHaveValue("");
    });
  });

  it("runs a connection test and renders the result", async () => {
    server.use(
      http.get("*/api/v1/workspaces/ws_1/llm-config", () =>
        HttpResponse.json({
          id: "llmcfg_test",
          provider: "mock",
          model: "mock-1",
          apiKeyHint: null,
          config: {},
          isActive: true,
          status: "validation_required",
          lastValidatedAt: null,
          authMethod: "api_key",
          oauthAccount: null,
        }),
      ),
    );
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-remove");
    await user.click(screen.getByTestId("llm-test"));
    const result = await screen.findByTestId("llm-test-result");
    expect(result).toHaveTextContent(/成功 — mock-1/);
  });

  it("signs in with ChatGPT and stores the credential", async () => {
    let polls = 0;
    let finished: unknown = null;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/chatgpt/login", () =>
        HttpResponse.json({
          flowId: "flow_1",
          mode: "device",
          verificationUrl: "https://auth.openai.com/codex/device",
          userCode: "ABCD-EFGH",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/chatgpt/login/flow_1", () => {
        polls += 1;
        return polls === 1
          ? HttpResponse.json({ status: "pending" })
          : HttpResponse.json({ status: "ready", account: "dev@example.com" });
      }),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/chatgpt/login/flow_1/finish",
        async ({ request }) => {
          finished = await request.json();
          return HttpResponse.json({
            id: "llmcfg_1",
            provider: "chatgpt",
            model: "gpt-5.6",
            apiKeyHint: null,
            config: {},
            isActive: true,
            status: "ready",
            lastValidatedAt: null,
            authMethod: "oauth",
            oauthAccount: "dev@example.com",
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "openai");
    await user.click(screen.getByLabelText(/sign in with chatgpt/i));
    await user.click(screen.getByTestId("chatgpt-signin-start"));

    // 设备码就是用户必须带到浏览器去的那串东西。
    expect(await screen.findByTestId("chatgpt-signin-pending")).toHaveTextContent("ABCD-EFGH");

    const ready = await screen.findByTestId("chatgpt-signin-ready", {}, { timeout: 3000 });
    expect(ready).toHaveTextContent(/dev@example.com/);
    expect(window.open).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/模型/), "gpt-5.6");
    await user.click(screen.getByLabelText(/ChatGPT 订阅/));
    await user.click(screen.getByTestId("chatgpt-signin-finish"));

    await waitFor(() => {
      expect(finished).toEqual({ credentialMode: "subscription", model: "gpt-5.6" });
    });
  });

  it("reports the status when the sign-in route answers an error", async () => {
    // 此处防的回归是：比 bundle 更旧的 API 返回 405，而
    // 面板只说「Could not start the sign-in.」，读起来像一个
    // 凭证被拒，而不是一个不存在的路由。
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/chatgpt/login", () =>
        HttpResponse.json({ detail: "Method Not Allowed" }, { status: 405 }),
      ),
    );
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "openai");
    await user.click(screen.getByLabelText(/sign in with chatgpt/i));
    await user.click(screen.getByTestId("chatgpt-signin-start"));

    const err = await screen.findByText(/启动登录失败/);
    expect(err).toHaveTextContent(/405/);
  });

  it("shows active config + Remove when configured", async () => {
    server.use(
      http.get("*/api/v1/workspaces/ws_1/llm-config", () =>
        HttpResponse.json({
          id: "llmcfg_1",
          provider: "anthropic",
          model: "claude-sonnet-4-5",
          apiKeyHint: "sk-a…7890",
          config: {},
          isActive: true,
          status: "validation_required",
          lastValidatedAt: null,
        }),
      ),
    );
    renderPanel();
    expect(await screen.findByTestId("llm-remove")).toBeInTheDocument();
    const status = screen.getByTestId("llm-current-status");
    // 以人名命名，而不是原始的服务商键。
    expect(status).toHaveTextContent(/Anthropic/);
    expect(status).toHaveTextContent(/待校验/);
    expect(screen.getByTestId("llm-validation-warning-banner")).toBeInTheDocument();
    expect(screen.getByTestId("llm-verify-banner-btn")).toBeInTheDocument();
  });

  it("signs in with Google on localhost by polling the loopback listener", async () => {
    let polls = 0;
    let finished: unknown = null;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "g_1",
          mode: "browser",
          authorizeUrl: "https://accounts.example/auth",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_1", () => {
        polls += 1;
        return polls === 1
          ? HttpResponse.json({ status: "pending" })
          : HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true });
      }),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_1/projects", () =>
        HttpResponse.json({ projects: [{ projectId: "my-project-123", name: "My Project" }] }),
      ),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/google/login/g_1/finish",
        async ({ request }) => {
          finished = await request.json();
          return HttpResponse.json({
            id: "cfg_1",
            provider: "google-vertex",
            model: "google/gemini-2.5-pro",
            config: {},
            isActive: true,
            status: "ready",
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));

    await screen.findByTestId("google-signin-ready", undefined, { timeout: 4000 });
    expect(screen.getByTestId("google-signin-ready")).toHaveTextContent(/dev@example.com/);
    expect(window.open).toHaveBeenCalledWith("https://accounts.example/auth", "_blank", "noopener");

    // Vertex 是需要项目的那个后端；Code Assist 是默认值。
    await user.click(screen.getByLabelText(/vertex ai/i));
    // 项目列表是可读的，所以这是选择而不是手输 id。
    await user.selectOptions(
      await screen.findByTestId("google-signin-project-select"),
      "my-project-123",
    );
    await user.click(screen.getByTestId("google-signin-finish"));

    await waitFor(() => {
      expect(finished).toEqual({
        model: "google/gemini-2.5-pro",
        backend: "vertex",
        gcpProject: "my-project-123",
        gcpLocation: "us-central1",
      });
    });
  });

  it("falls back to pasting the callback URL when loopback cannot be reached", async () => {
    let submitted: unknown = null;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "g_2",
          mode: "paste",
          authorizeUrl: "https://accounts.example/auth",
          intervalS: 2,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_2", () => {
        throw new Error("paste mode must not poll — there is no listener to wait on");
      }),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/google/login/g_2/callback",
        async ({ request }) => {
          submitted = await request.json();
          return HttpResponse.json({
            status: "ready",
            email: "dev@example.com",
            hasRefreshToken: true,
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));

    const url = "http://127.0.0.1:8765/?state=abc&code=4/xyz";
    await user.type(await screen.findByTestId("google-signin-callback-url"), url);
    await user.click(screen.getByTestId("google-signin-submit-url"));

    await screen.findByTestId("google-signin-ready");
    expect(submitted).toEqual({ callbackUrl: url });
  });

  it("offers no auth choice for a vendor that has only one way in", async () => {
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");

    // Anthropic 只接受密钥，除此之外什么都没有 —— 只有一个选项的单选是噪音。
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "anthropic");
    expect(screen.queryByTestId("llm-auth-method")).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/^服务商$/), "openai");
    expect(screen.getByTestId("llm-auth-method")).toBeInTheDocument();
  });

  it("puts each sign-in under the vendor it authenticates to", async () => {
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");

    await user.selectOptions(screen.getByLabelText(/^服务商$/), "openai");
    expect(screen.getByLabelText(/sign in with chatgpt/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/sign in with google/i)).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    expect(screen.getByLabelText(/sign in with google/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/sign in with chatgpt/i)).not.toBeInTheDocument();
  });

  it("renders one form body at a time", async () => {
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");

    // 两个主体都带有 Model 字段；把它们一起渲染会让每一个
    // 使本文件中的 getByLabelText(/模型/) 产生歧义。
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    expect(screen.getByTestId("google-signin")).toBeInTheDocument();
    expect(screen.queryByTestId("llm-save")).not.toBeInTheDocument();

    await user.click(screen.getByLabelText(/粘贴密钥/));
    expect(screen.queryByTestId("google-signin")).not.toBeInTheDocument();
    expect(screen.getByTestId("llm-save")).toBeInTheDocument();
  });

  it("drops back to the key form when the new vendor has no sign-in", async () => {
    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");

    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    expect(screen.getByTestId("google-signin")).toBeInTheDocument();

    // Anthropic 没有登录方式 —— 过期的选项不能让面板变成死面板。
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "anthropic");
    expect(screen.queryByTestId("google-signin")).not.toBeInTheDocument();
    expect(screen.getByTestId("llm-save")).toBeInTheDocument();
  });

  it("saves the provider key the picked vendor maps to", async () => {
    let saved: unknown = null;
    server.use(
      http.put("*/api/v1/workspaces/ws_1/llm-config", async ({ request }) => {
        saved = await request.json();
        return HttpResponse.json({
          id: "cfg_1",
          provider: "gemini",
          model: "gemini-2.5-pro",
          config: {},
          isActive: true,
          status: "ready",
        });
      }),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    // 服务商显示为「Google」；存储的 provider 键仍是 `gemini`。
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.type(screen.getByLabelText(/模型/), "gemini-2.5-pro");
    await user.type(screen.getByLabelText(/API 密钥/), "AIza-secret");
    await user.click(screen.getByTestId("llm-save"));

    await waitFor(() => {
      expect(saved).toMatchObject({ provider: "gemini", model: "gemini-2.5-pro" });
    });
  });

  it("still lets the sign-in finish when the project list cannot be read", async () => {
    let finished: unknown = null;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "g_3",
          mode: "paste",
          authorizeUrl: "https://x/auth",
          intervalS: 2,
        }),
      ),
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login/g_3/callback", () =>
        HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true }),
      ),
      // Resource Manager 被禁用，或该账号没有权限。
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_3/projects", () =>
        HttpResponse.json({ projects: [] }),
      ),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/google/login/g_3/finish",
        async ({ request }) => {
          finished = await request.json();
          return HttpResponse.json({
            id: "cfg_1",
            provider: "google-vertex",
            model: "google/gemini-2.5-pro",
            config: {},
            isActive: true,
            status: "ready",
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));
    await user.type(
      await screen.findByTestId("google-signin-callback-url"),
      "http://127.0.0.1:8765/?state=s&code=4/x",
    );
    await user.click(screen.getByTestId("google-signin-submit-url"));

    await user.click(screen.getByLabelText(/vertex ai/i));
    // 没有列表，所以 id 需要手输 —— 登录本身仍然是好的。
    const input = await screen.findByTestId("google-signin-project-input");
    await user.type(input, "typed-project");
    await user.click(screen.getByTestId("google-signin-finish"));

    await waitFor(() => {
      expect(finished).toMatchObject({
        backend: "vertex",
        gcpProject: "typed-project",
        gcpLocation: "us-central1",
      });
    });
  });

  it("warns before a sign-in is spent on an unlicensed session", async () => {
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/chatgpt/login", () =>
        HttpResponse.json({
          flowId: "c_1",
          mode: "browser",
          authorizeUrl: "https://x/a",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/chatgpt/login/c_1", () =>
        HttpResponse.json({ status: "ready", account: "dev@example.com" }),
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "openai");
    await user.click(screen.getByLabelText(/sign in with chatgpt/i));
    await user.click(screen.getByTestId("chatgpt-signin-start"));
    await screen.findByTestId("chatgpt-signin-ready");

    // API 密钥模式最终得到的是带授权的真实密钥 —— 无需警告。
    expect(screen.queryByTestId("unlicensed-session-notice")).not.toBeInTheDocument();

    await user.click(screen.getByLabelText(/ChatGPT 订阅/));
    expect(screen.getByTestId("unlicensed-session-notice")).toBeInTheDocument();
  });

  it("asks for nothing when the sign-in is spent on code assist", async () => {
    let finished: unknown = null;
    let projectsAsked = false;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "g_4",
          mode: "browser",
          authorizeUrl: "https://x/a",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_4", () =>
        HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/g_4/projects", () => {
        projectsAsked = true;
        return HttpResponse.json({ projects: [] });
      }),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/google/login/g_4/finish",
        async ({ request }) => {
          finished = await request.json();
          return HttpResponse.json({
            id: "cfg_1",
            provider: "google-codeassist",
            model: "gemini-2.5-pro",
            config: {},
            isActive: true,
            status: "ready",
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));
    await screen.findByTestId("google-signin-ready");

    // 这个后端的全部要点：账号已经知道它的项目。
    expect(screen.queryByTestId("google-signin-project-select")).not.toBeInTheDocument();
    expect(screen.queryByTestId("google-signin-project-input")).not.toBeInTheDocument();
    // 这会消耗一个未授权会话，所以它如实说明。
    expect(screen.getByTestId("unlicensed-session-notice")).toBeInTheDocument();

    await user.click(screen.getByTestId("google-signin-finish"));

    await waitFor(() => {
      expect(finished).toEqual({ model: "gemini-2.5-pro", backend: "code_assist" });
    });
    // 它也从未去索取它并不需要的项目列表。
    expect(projectsAsked).toBe(false);
  });

  it("signs in to antigravity with its own oauth client and no key option", async () => {
    let startBody: unknown = null;
    let finished: unknown = null;
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", async ({ request }) => {
        startBody = await request.json();
        return HttpResponse.json({
          flowId: "a_1",
          mode: "browser",
          authorizeUrl: "https://x/a",
          intervalS: 1,
        });
      }),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/a_1", () =>
        HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true }),
      ),
      http.post(
        "*/api/v1/workspaces/ws_1/llm-config/google/login/a_1/finish",
        async ({ request }) => {
          finished = await request.json();
          return HttpResponse.json({
            id: "cfg_1",
            provider: "antigravity",
            model: "gemini-2.5-pro",
            config: {},
            isActive: true,
            status: "ready",
          });
        },
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "antigravity");

    // 这个没有需要粘贴的密钥，因此不提供选择 ——
    // 登录面板就是该服务商本身。
    expect(screen.queryByTestId("llm-auth-method")).not.toBeInTheDocument();
    expect(screen.getByTestId("google-signin")).toBeInTheDocument();

    await user.click(screen.getByTestId("google-signin-start"));
    expect(startBody).toEqual({ mode: "auto", variant: "antigravity" });

    await screen.findByTestId("google-signin-ready");
    // 只有一个后端，因此没有后端选择，也没有项目提问。
    expect(screen.queryByLabelText(/vertex ai/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("google-signin-project-input")).not.toBeInTheDocument();

    await user.click(screen.getByTestId("google-signin-finish"));
    await waitFor(() => {
      expect(finished).toEqual({ model: "gemini-2.5-pro", backend: "code_assist" });
    });
  });

  it("offers the models the account can call, and lets one be typed when it cannot", async () => {
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "m_1",
          mode: "browser",
          authorizeUrl: "https://x/a",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/m_1", () =>
        HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/m_1/models", () =>
        HttpResponse.json({ provider: "google-codeassist", models: [{ id: "gemini-2.5-pro" }] }),
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));

    const select = await screen.findByTestId("google-signin-model-select");
    expect(select).toBeInTheDocument();
    await user.selectOptions(select, "gemini-2.5-pro");
  });

  it("falls back to a typed model when the list cannot be read", async () => {
    server.use(
      http.post("*/api/v1/workspaces/ws_1/llm-config/google/login", () =>
        HttpResponse.json({
          flowId: "m_2",
          mode: "browser",
          authorizeUrl: "https://x/a",
          intervalS: 1,
        }),
      ),
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/m_2", () =>
        HttpResponse.json({ status: "ready", email: "dev@example.com", hasRefreshToken: true }),
      ),
      // 该端点没有文档；空答案不应阻止保存。
      http.get("*/api/v1/workspaces/ws_1/llm-config/google/login/m_2/models", () =>
        HttpResponse.json({ provider: "google-codeassist", models: [] }),
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");
    await user.selectOptions(screen.getByLabelText(/^服务商$/), "google");
    await user.click(screen.getByLabelText(/sign in with google/i));
    await user.click(screen.getByTestId("google-signin-start"));

    expect(await screen.findByTestId("google-signin-model-input")).toBeInTheDocument();
    expect(screen.queryByTestId("google-signin-model-select")).not.toBeInTheDocument();
  });

  it("pre-populates form fields from active config and allows testing without saving first", async () => {
    server.use(
      http.get("*/api/v1/workspaces/ws_1/llm-config", () =>
        HttpResponse.json({
          id: "llmcfg_custom",
          provider: "custom",
          model: "agy",
          apiKeyHint: null,
          config: { base_url: "http://localhost:20128/v1" },
          isActive: true,
          status: "ready",
          lastValidatedAt: "2026-09-18T12:00:00Z",
          authMethod: "api_key",
          oauthAccount: null,
        }),
      ),
    );

    renderPanel();
    await screen.findByTestId("llm-remove");

    // 表单应基于活动的自定义配置预填
    await waitFor(() => {
      expect(screen.getByLabelText(/^服务商$/)).toHaveValue("custom");
      expect(screen.getByLabelText(/模型/)).toHaveValue("agy");
      expect(screen.getByLabelText(/基础 URL/)).toHaveValue("http://localhost:20128/v1");
    });

    const testBtn = screen.getByTestId("llm-test");
    expect(testBtn).toHaveTextContent("测试连接");
    expect(testBtn).not.toBeDisabled();
  });

  it("updates test button to Save & Test when form is edited and saves before test", async () => {
    let savedBody: unknown = null;
    server.use(
      http.get("*/api/v1/workspaces/ws_1/llm-config", () =>
        HttpResponse.json(null, { status: 404 }),
      ),
      http.put("*/api/v1/workspaces/ws_1/llm-config", async ({ request }) => {
        savedBody = await request.json();
        return HttpResponse.json({
          id: "llmcfg_new",
          provider: "anthropic",
          model: "claude-sonnet-4-5",
          apiKeyHint: "sk-••••1234",
          config: {},
          isActive: true,
          status: "validation_required",
          lastValidatedAt: null,
          authMethod: "api_key",
          oauthAccount: null,
        });
      }),
      http.post("*/api/v1/workspaces/ws_1/llm-config/test", () =>
        HttpResponse.json({ ok: true, latencyMs: 150, modelEcho: "claude-sonnet-4-5" }),
      ),
    );

    renderPanel();
    const user = userEvent.setup();
    await screen.findByTestId("llm-none");

    const testBtn = screen.getByTestId("llm-test");
    expect(testBtn).toBeDisabled();

    // 往草稿里输入一个模型名
    await user.type(screen.getByLabelText(/模型/), "claude-sonnet-4-5");
    expect(testBtn).toHaveTextContent("测试连接");
    expect(testBtn).not.toBeDisabled();

    // 点击「测试连接」（会先保存草稿）
    await user.click(testBtn);

    await waitFor(() => {
      expect(savedBody).toEqual({
        provider: "anthropic",
        model: "claude-sonnet-4-5",
        config: {},
      });
    });

    const result = await screen.findByTestId("llm-test-result");
    expect(result).toHaveTextContent(/成功 — claude-sonnet-4-5/);
  });
});
