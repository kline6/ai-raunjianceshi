import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it } from "vitest";

import { LlmStatusBadge } from "@/components/shared/LlmStatusBadge";
import { useCapabilitySync } from "@/hooks/use-capability-sync";
import i18n from "@/i18n";
import { setWsTransport } from "@/lib/ws-client";
import { server } from "@/mocks/server";
import { CLOUD_CAPS, setCaps, ZERO_CAPS } from "@/test/capabilities";
import { MockWs } from "@/test/mock-ws";
import { useActiveWorkspace } from "@/stores/use-active-workspace";
import { useCapabilities } from "@/stores/use-capabilities";

function Harness(): React.ReactElement {
  useCapabilitySync();
  return <LlmStatusBadge />;
}

function renderHarness(): void {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <Harness />
    </QueryClientProvider>,
  );
}

/** 把 capabilities 端点路由到本次测试给定的快照。 */
function mockCapabilitiesEndpoint(caps: Parameters<typeof HttpResponse.json>[1] | object): void {
  server.use(http.get("*/capabilities", () => HttpResponse.json(caps)));
}

describe("localized LLM status", () => {
  const initialLanguage = i18n.language;

  afterEach(async () => {
    cleanup();
    useActiveWorkspace.setState({ workspaceId: null });
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
    await i18n.changeLanguage(initialLanguage);
  });

  it.each([
    ["zh", "LLM 未连接", "打开设置", "LLM 待校验", "测试连接", "校验失败", "LLM 就绪"],
    [
      "en",
      "LLM disconnected",
      "Open settings",
      "LLM not validated",
      "Test connection",
      "Validation failed",
      "LLM ready",
    ],
  ])(
    "renders disconnected, unverified, error and ready states in %s",
    async (locale, disconnected, settings, pending, testConnection, failed, ready) => {
      await i18n.changeLanguage(locale);
      const user = userEvent.setup();
      setCaps(ZERO_CAPS);
      useActiveWorkspace.setState({ workspaceId: "ws_1" });
      render(<LlmStatusBadge />);
      const badge = screen.getByTestId("llm-status-badge");
      expect(badge).toHaveTextContent(disconnected);
      await user.click(badge);
      expect(screen.getByRole("link")).toHaveTextContent(settings);
      expect(screen.queryByTestId("llm-popover-test-btn")).not.toBeInTheDocument();

      setCaps({ ...CLOUD_CAPS, llm: { ...CLOUD_CAPS.llm, status: "validation_required" } });
      expect(badge).toHaveTextContent(pending);
      const testButton = screen.getByTestId("llm-popover-test-btn");
      expect(testButton).toHaveTextContent(testConnection);
      server.use(
        http.post("*/api/v1/workspaces/ws_1/llm-config/test", () =>
          HttpResponse.json({
            ok: false,
            latencyMs: 10,
            error: { code: "UNAVAILABLE", message: "Offline" },
          }),
        ),
      );
      await user.click(testButton);
      const result = await screen.findByTestId("llm-popover-test-result");
      expect(result).toHaveTextContent(failed);
      expect(result).toHaveTextContent("UNAVAILABLE");
      expect(result).toHaveTextContent("Offline");

      setCaps(CLOUD_CAPS);
      expect(screen.getByTestId("llm-status-badge-popover")).toHaveTextContent(ready);
      expect(badge).toHaveTextContent("claude-opus-4-7");
    },
  );
});

describe("header LLM status immediacy", () => {
  afterEach(() => {
    cleanup();
    useActiveWorkspace.setState({ workspaceId: null });
    useCapabilities.setState({ capabilities: null, loading: true, error: null });
  });

  it("flips the badge to ready the moment capability.changed arrives", async () => {
    setCaps(ZERO_CAPS);
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    const ws = new MockWs();
    const restore = setWsTransport(ws);
    mockCapabilitiesEndpoint(CLOUD_CAPS);
    renderHarness();

    const badge = screen.getByTestId("llm-status-badge");
    expect(badge).toHaveAttribute("data-llm-status", "not_configured");

    act(() => {
      ws.emit({
        topic: "workspace:ws_1",
        event: "capability.changed",
        data: { llmStatus: "ready" },
      });
    });
    // 处理函数会触发异步重新拉取；先让它落定再断言。
    await waitFor(() => {
      expect(screen.getByTestId("llm-status-badge")).toHaveAttribute("data-llm-status", "ready");
    });
    restore();
  });

  it("flips the badge back to disconnected on a disconnect event", async () => {
    setCaps(CLOUD_CAPS);
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    const ws = new MockWs();
    const restore = setWsTransport(ws);
    mockCapabilitiesEndpoint(ZERO_CAPS);
    renderHarness();

    expect(screen.getByTestId("llm-status-badge")).toHaveAttribute("data-llm-status", "ready");

    act(() => {
      ws.emit({
        topic: "workspace:ws_1",
        event: "capability.changed",
        data: { llmStatus: "not_configured" },
      });
    });

    await waitFor(() => {
      expect(screen.getByTestId("llm-status-badge")).toHaveAttribute(
        "data-llm-status",
        "not_configured",
      );
    });
    restore();
  });

  it("never reports connected from the refetch when the endpoint still says disconnected", () => {
    // 乐观连接的回归：store 只能镜像
    // 后端快照 —— 一个没有就绪状态变化的事件无法凭空造出
    // 一个已连接状态。
    setCaps(ZERO_CAPS);
    useActiveWorkspace.setState({ workspaceId: "ws_1" });
    const ws = new MockWs();
    const restore = setWsTransport(ws);
    mockCapabilitiesEndpoint(ZERO_CAPS);
    renderHarness();

    act(() => {
      ws.emit({
        topic: "workspace:ws_1",
        event: "capability.changed",
        data: { llmStatus: "validation_required" },
      });
    });

    expect(useCapabilities.getState().capabilities?.llm.status).toBe("not_configured");
    restore();
  });
});
