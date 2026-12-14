import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRouter,
} from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "@/i18n";
import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { CLOUD_CAPS, ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";

function renderDefects() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ["/defects"] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("Defects screen", () => {
  beforeAll(async () => {
    await i18n.changeLanguage("zh");
  });
  afterAll(async () => {
    await i18n.changeLanguage("en");
  });
  beforeEach(() => {
    setCaps(ZERO_CAPS);
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({ id: "u_demo", email: "2213858962@qq.com", name: "张敏", memberships: [{ workspace_id: "ws_1", role: "OWNER", workspace: { id: "ws_1", slug: "demo", name: "Demo" } }] }),
      ),
    );
    vi.stubGlobal("location", { pathname: "/defects", assign: vi.fn(), origin: "http://localhost" });
  });
  afterEach(() => {
    resetCaps();
    vi.unstubAllGlobals();
  });

  it("renders the skeleton before /defects resolves", async () => {
    server.use(
      http.get("*/api/v1/defects", async () => {
        await new Promise((r) => setTimeout(r, 50));
        return HttpResponse.json({ items: [], meta: { limit: 50, nextCursor: null } });
      }),
    );
    renderDefects();
    expect(await screen.findByTestId("defects-skeleton")).toBeInTheDocument();
  });

  it("renders defect cards when there is data", async () => {
    renderDefects();
    const list = await screen.findByTestId("defects-list", undefined, { timeout: 3000 });
    expect(list.querySelectorAll('[data-testid="defect-card"]').length).toBeGreaterThanOrEqual(2);
  });

  it("renders the empty state when there are no defects", async () => {
    server.use(
      http.get("*/api/v1/defects", () =>
        HttpResponse.json({ items: [], meta: { limit: 50, nextCursor: null } }),
      ),
    );
    renderDefects();
    expect(
      await screen.findByText(/没有未关闭的缺陷/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("renders the error fallback when /defects 500s", async () => {
    server.use(
      http.get("*/api/v1/defects", () =>
        HttpResponse.json({ code: "BOOM", message: "nope" }, { status: 500 }),
      ),
    );
    renderDefects();
    expect(
      await screen.findByText(/缺陷加载失败/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("ZERO tier: each defect renders 'Manual triage' card, no agent callout, no auto-filed badge", async () => {
    renderDefects();
    await screen.findByTestId("defects-list", undefined, { timeout: 3000 });
    expect(screen.getAllByTestId("defect-manual-triage").length).toBeGreaterThan(0);
    expect(screen.queryByTestId("agent-insight")).toBeNull();
    expect(screen.queryByTestId("defects-auto-filed")).toBeNull();
  });

  it("CLOUD tier: agent diagnosis callout + auto-filed badge render", async () => {
    setCaps(CLOUD_CAPS);
    server.use(
      http.get("*/capabilities", () => HttpResponse.json(CLOUD_CAPS)),
      http.get("*/api/v1/capabilities", () => HttpResponse.json(CLOUD_CAPS)),
    );
    renderDefects();
    await screen.findByTestId("defects-list", undefined, { timeout: 3000 });
    expect(screen.getAllByTestId("agent-insight").length).toBeGreaterThan(0);
    expect(screen.queryByTestId("defects-auto-filed")).toBeInTheDocument();
    expect(screen.getByTestId("defects-auto-filed")).toHaveTextContent("1");
    expect(screen.getByTestId("agent-insight")).toHaveTextContent("Check the token refresh response.");
    expect(screen.getByTestId("agent-insight-confidence")).toHaveTextContent("73%");
    expect(screen.getAllByTestId("defect-stack")[0]).toHaveTextContent("Token refresh failed");
    expect(screen.queryByText(/checkout.py:142/)).toBeNull();
  });

  it.each([
    { ready: false, error: "LLM_NOT_READY: workspace model not configured" },
    { ready: true, error: "MCP_TOOL_FAILED: jsonpath $.status: 'ok' != 'broken'" },
  ])("renders the observed failure and follows its internal run ID (ready=$ready)", async ({ ready, error }) => {
    const user = userEvent.setup();
    const caps = ready ? CLOUD_CAPS : ZERO_CAPS;
    setCaps(caps);
    const detail = vi.fn();
    server.use(
      http.get("*/capabilities", () => HttpResponse.json(caps)),
      http.get("*/api/v1/defects", () =>
        HttpResponse.json({
          items: [{
            id: "def_abc",
            public_id: "SUIT-1000",
            run_id: "run_123",
            title: "Status check",
            status: "OPEN",
            severity: "MEDIUM",
            created_by: "system",
            created_at: "2026-05-25T11:00:00Z",
            updated_at: "2026-05-25T11:00:00Z",
            failure_message: error,
            diagnosis_summary: ready ? "Insufficient evidence; manual triage required." : null,
            diagnosis_confidence: ready ? 0 : null,
            agent_diagnosis_kind: ready ? "MANUAL_TRIAGE" : "INFRA",
          }],
          meta: { limit: 20, nextCursor: null },
        }),
      ),
      http.get("*/api/v1/defects/:defectId", () => {
        detail();
        return HttpResponse.json({ detail: "unexpected lookup" }, { status: 404 });
      }),
    );
    const router = renderDefects();
    expect(await screen.findByTestId("defect-stack")).toHaveTextContent(error);
    expect(screen.getByTestId("defect-manual-triage")).toHaveTextContent(ready ? "MANUAL_TRIAGE" : "INFRA");
    expect(screen.queryByTestId("agent-insight")).toBeNull();
    expect(screen.queryByTestId("defects-auto-filed")).toBeNull();
    expect(screen.queryByText(/checkout.py:142|expected 200 got 500/)).toBeNull();
    await user.click(screen.getByTestId("defect-open-run-btn"));
    expect(await screen.findByTestId("run-summary-card")).toBeVisible();
    expect(router.state.location.pathname).toBe("/runs/run_123");
    expect(detail).not.toHaveBeenCalled();
  });

  it("shows the missing-evidence state and lets users retry a failed legacy lookup", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("*/api/v1/defects/def_02", () =>
        HttpResponse.json({ detail: "defect not found" }, { status: 404 }),
      ),
    );
    renderDefects();
    const cards = await screen.findAllByTestId("defect-card");
    expect(cards[1]).toHaveTextContent("暂无关联步骤的失败信息");
    const button = screen.getAllByTestId("defect-open-run-btn")[1]!;
    await user.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent("defect not found");
    expect(button).toBeEnabled();
  });

  it("M1d-32: clicking 'Open run' fetches defect detail and navigates to /runs/$runId", async () => {
    const user = userEvent.setup();
    let detailFetched = "";
    server.use(
      http.get("*/api/v1/defects/:defectId", ({ params }) => {
        detailFetched = String(params["defectId"]);
        return HttpResponse.json({
          id: `def_${String(params["defectId"])}`,
          public_id: String(params["defectId"]),
          title: "Linked defect",
          description: null,
          severity: "HIGH",
          status: "OPEN",
          agent_diagnosis_kind: "MANUAL_TRIAGE",
          run_public_id: "RUN-777",
          test_case_public_id: "TC-101",
          requirement_public_id: null,
          assignee_id: null,
          component: null,
          workspace_id: "ws_demo",
          external_issues: [],
          created_at: "2026-05-01T08:00:00Z",
          updated_at: "2026-05-25T14:30:00Z",
        });
      }),
    );

    const router = renderDefects();
    await screen.findByTestId("defects-list", undefined, { timeout: 3000 });
    const openRunBtns = await screen.findAllByTestId("defect-open-run-btn");
    await user.click(openRunBtns[0] as HTMLElement);

    await waitFor(() => {
      expect(detailFetched).toBe("def_01");
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/runs/RUN-777");
    });
  });

  it("M1d-32: defect with null run_public_id falls back to disabled tooltip", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("*/api/v1/defects/:defectId", ({ params }) =>
        HttpResponse.json({
          id: `def_${String(params["defectId"])}`,
          public_id: String(params["defectId"]),
          title: "Defect without run",
          description: null,
          severity: "HIGH",
          status: "OPEN",
          agent_diagnosis_kind: "MANUAL_TRIAGE",
          run_public_id: null,
          test_case_public_id: null,
          requirement_public_id: null,
          assignee_id: null,
          component: null,
          workspace_id: "ws_demo",
          external_issues: [],
          created_at: "2026-05-01T08:00:00Z",
          updated_at: "2026-05-25T14:30:00Z",
        }),
      ),
    );

    renderDefects();
    await screen.findByTestId("defects-list", undefined, { timeout: 3000 });
    const openRunBtns = await screen.findAllByTestId("defect-open-run-btn");
    await user.click(openRunBtns[0] as HTMLElement);

    await waitFor(() => {
      // 拉取返回 run_public_id 为 null 后，激活按钮
      // 消失，由 DisabledTooltip 包装器接管。
      expect(screen.queryAllByTestId("defect-open-run-btn").length).toBeLessThan(
        openRunBtns.length,
      );
    });
  });
});
