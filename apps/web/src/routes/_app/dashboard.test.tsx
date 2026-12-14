import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, createMemoryHistory, createRouter } from "@tanstack/react-router";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "@/i18n";
import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { CLOUD_CAPS, ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";
import { installMockWs } from "@/test/mock-ws";
import { useActiveProject } from "@/stores/use-active-project";
import { useActiveWorkspace } from "@/stores/use-active-workspace";

// 引导关闭状态按工作区存取（进度是按工作区的）。
const ONBOARDING_DISMISS_KEY = "divine.onboardingDismissed:ws_demo";

// Recharts 在 jsdom 中表现不好（ResponsiveContainer 需要布局）。
// 把仪表盘图表用到的模块打桩，以便懒加载导入能解析
// 替换为仍渲染子元素的空操作组件。
vi.mock("recharts", () => {
  const Pass = (props: { children?: React.ReactNode }) => <>{props.children}</>;
  return {
    ResponsiveContainer: Pass,
    LineChart: Pass,
    Line: () => null,
    XAxis: () => null,
    YAxis: () => null,
    Tooltip: () => null,
  };
});

const ME = {
  id: "u_demo",
  email: "2213858962@qq.com",
  name: "张敏 Demo",
  avatar_url: null,
  memberships: [],
};

function renderDashboardWithProject(projectId: string | null): void {
  useActiveProject.setState({ projectId });
  renderDashboard();
}

function meHandler(role?: "OWNER" | "ADMIN" | "QA" | "VIEWER") {
  return http.get("*/api/v1/auth/me", () =>
    HttpResponse.json(
      role
        ? {
            ...ME,
            memberships: [
              {
                workspace_id: "ws_demo",
                role,
                workspace: { id: "ws_demo", slug: "demo", name: "Demo" },
              },
            ],
          }
        : ME,
    ),
  );
}

function renderDashboard() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ["/dashboard"] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("Dashboard screen", () => {
  beforeEach(() => installMockWs().restore);
  beforeEach(async () => {
    await i18n.changeLanguage("zh");
    setCaps(ZERO_CAPS);
    server.use(meHandler());
    // 仪表盘以活动项目为门禁（项目作用域的分析
    // 没有则返回 422）。生产环境在 `_app.beforeLoad` 中种入；测试
    // 直接种入 store。
    useActiveProject.setState({ projectId: "prj_demo" });
  });
  afterEach(() => {
    resetCaps();
    vi.unstubAllGlobals();
    useActiveProject.setState({ projectId: null });
    useActiveWorkspace.setState({ workspaceId: null });
    if (typeof localStorage !== "undefined") {
      localStorage.removeItem(ONBOARDING_DISMISS_KEY);
    }
  });

  it("renders the loading skeleton before data resolves", async () => {
    // 让每个分析调用都延迟，以便观察到 Suspense 回退。
    server.use(
      http.get("*/api/v1/analytics/*", async () => {
        await new Promise((r) => setTimeout(r, 50));
        return HttpResponse.json({});
      }),
    );
    renderDashboard();
    expect(await screen.findByTestId("dashboard-skeleton")).toBeInTheDocument();
  });

  it("renders KPI cards, charts, recent runs, readiness when data resolves (ZERO)", async () => {
    renderDashboard();
    // 来自测试夹具的 KPI 值：passRate=0.92、runCount=84。
    const kpis = await screen.findByTestId("dashboard-kpis", undefined, { timeout: 3000 });
    expect(kpis.textContent).toContain("92%");
    expect(screen.getByTestId("dashboard-pass-rate")).toBeInTheDocument();
    expect(screen.getByTestId("dashboard-coverage")).toBeInTheDocument();
    expect(screen.getByTestId("dashboard-recent-runs")).toBeInTheDocument();
    expect(screen.getByTestId("dashboard-readiness")).toBeInTheDocument();
  });

  it("shows '—' placeholders in KPI cards when there are zero runs", async () => {
    server.use(
      http.get("*/api/v1/analytics/kpis", () =>
        HttpResponse.json({ passRate: 0, runCount: 0, avgDurationMs: 0, defectsOpen: 0 }),
      ),
    );
    renderDashboard();
    const kpis = await screen.findByTestId("dashboard-kpis", undefined, { timeout: 3000 });
    expect(kpis.textContent).toContain("—");
  });

  it("renders the ErrorBoundary fallback when an analytics call 500s", async () => {
    server.use(
      http.get("*/api/v1/analytics/kpis", () =>
        HttpResponse.json({ code: "BOOM", message: "nope" }, { status: 500 }),
      ),
    );
    renderDashboard();
    expect(
      await screen.findByText(/仪表盘加载失败/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("ZERO tier: agent activity card shows 'Agent disabled' empty state", async () => {
    server.use(meHandler("OWNER"));
    renderDashboard();
    const card = await screen.findByTestId("dashboard-agent-activity", undefined, {
      timeout: 3000,
    });
    expect(card).toHaveTextContent(/AI 代理未启用/);
  });

  it("CLOUD tier: agent activity card renders feed items when present", async () => {
    setCaps(CLOUD_CAPS);
    server.use(
      meHandler("ADMIN"),
      http.get("*/api/v1/audit-logs", () =>
        HttpResponse.json({
          items: [
            {
              id: "evt_1",
              action: "agent.diagnose",
              actor: "agent",
              message: "Diagnosed RUN-1002 as REGRESSION",
              at: "2026-05-29T10:00:00Z",
            },
            {
              id: "evt_2",
              action: "agent.generate",
              resourceType: "test_case",
              resourceId: "TC-7",
              createdAt: "2026-05-29T10:01:00Z",
            },
          ],
        }),
      ),
    );
    renderDashboard();
    await waitFor(
      () => {
        expect(screen.getByTestId("dashboard-agent-activity")).toHaveTextContent(
          /Diagnosed RUN-1002/,
        );
        expect(screen.getByTestId("dashboard-agent-activity")).toHaveTextContent(
          "test_case · TC-7",
        );
      },
      { timeout: 3000 },
    );
  });

  it("changes both analytics windows and uses only terminal runs in the donut", async () => {
    mockGate("NOT_RUN");
    const periods = new Set<string>();
    server.use(
      http.get("*/api/v1/analytics/kpis", ({ request }) => {
        const period = new URL(request.url).searchParams.get("period");
        periods.add("kpis:" + period);
        return HttpResponse.json({
          passRate: period === "30d" ? 0.75 : 0.5,
          runCount: 8,
          avgDurationMs: 1200,
          defectsOpen: 3,
        });
      }),
      http.get("*/api/v1/analytics/pass-rate", ({ request }) => {
        periods.add("trend:" + new URL(request.url).searchParams.get("period"));
        return HttpResponse.json({ total: 4, series: [{ date: "2026-09-08", passRate: 0.75 }] });
      }),
    );
    renderDashboard();
    const dashboard = await screen.findByTestId("dashboard-kpis", undefined, { timeout: 3000 });
    expect(dashboard).toHaveTextContent("50%");
    // 总覆盖率 = (48 + 280 + 76) / (50 + 320 + 88)，不对三个百分比求平均。
    expect(dashboard).toHaveTextContent("88%");
    fireEvent.change(screen.getByRole("combobox", { name: "执行统计时间范围" }), {
      target: { value: "30" },
    });
    await waitFor(() => expect(screen.getByTestId("dashboard-kpis")).toHaveTextContent("75%"));
    expect(periods).toEqual(new Set(["kpis:7d", "trend:7d", "kpis:30d", "trend:30d"]));
    const results = screen.getByTestId("dashboard-pass-rate");
    expect(results).toHaveTextContent("通过3失败1");
    fireEvent.click(within(results).getByRole("button", { name: "每日通过率" }));
    expect(screen.getByTestId("pass-rate-chart-single")).toHaveTextContent("75%");
  });

  it("distinguishes a project with no terminal runs from a failed run and empty suites from zero coverage", async () => {
    server.use(
      http.get("*/api/v1/analytics/kpis", () =>
        HttpResponse.json({ passRate: 0, runCount: 1, avgDurationMs: 0, defectsOpen: 3 }),
      ),
      http.get("*/api/v1/analytics/pass-rate", () => HttpResponse.json({ total: 0, series: [] })),
      http.get("*/api/v1/analytics/coverage", () =>
        HttpResponse.json({
          bySuite: [
            { suiteId: "empty", name: "Empty", covered: 0, total: 0, coverage: 0 },
            { suiteId: "untested", name: "Untested", covered: 0, total: 1, coverage: 0 },
          ],
        }),
      ),
    );
    renderDashboard();
    const kpis = await screen.findByTestId("dashboard-kpis", undefined, { timeout: 3000 });
    expect(
      within(kpis)
        .getAllByTestId("kpi-card-value")
        .map((n) => n.textContent),
    ).toEqual(["1", "—", "0%", "3"]);
    expect(screen.getByTestId("dashboard-coverage")).toHaveTextContent("Empty0/0—Untested0/10%");
  });

  it("filters the displayed runs, links to details, and lists open and in-progress defects", async () => {
    mockGate("NOT_RUN");
    renderDashboard();
    const recent = await screen.findByTestId("dashboard-recent-runs", undefined, { timeout: 3000 });
    expect(within(recent).getAllByTestId("recent-run-row")).toHaveLength(3);
    fireEvent.click(within(recent).getByRole("button", { name: /失败 1/ }));
    expect(within(recent).getAllByTestId("recent-run-row")).toHaveLength(1);
    expect(within(recent).getByRole("link", { name: /详情/ })).toHaveAttribute(
      "href",
      "/runs/run_02",
    );
    fireEvent.click(within(recent).getByRole("button", { name: /通过 1/ }));
    expect(within(recent).getByRole("link", { name: /详情/ })).toHaveAttribute(
      "href",
      "/runs/run_01",
    );
    expect(screen.getByTestId("dashboard-defects")).toHaveTextContent("DEF-201");
    expect(screen.getByTestId("dashboard-defects")).toHaveTextContent("DEF-202");
  });

  it("does not show old defects after switching to an empty project", async () => {
    mockGate("NOT_RUN");
    const queried = new Set<string>();
    server.use(
      http.get("*/api/v1/defects", ({ request }) => {
        const params = new URL(request.url).searchParams;
        const projectId = params.get("projectId") ?? "";
        queried.add(projectId);
        return HttpResponse.json({
          items: projectId === "prj_demo" && params.get("status") === "OPEN"
            ? [{ id: "scoped-defect", public_id: "SUIT-SCOPE", title: "Project A defect",
                 severity: "HIGH", status: "OPEN", created_at: "2026-12-13T00:00:00Z" }]
            : [],
          meta: { nextCursor: null, limit: 20 },
        });
      }),
    );
    renderDashboard();
    expect(await screen.findByText("SUIT-SCOPE")).toBeInTheDocument();
    act(() => useActiveProject.setState({ projectId: "prj_empty" }));
    await waitFor(() => expect(queried.has("prj_empty")).toBe(true));
    expect(await screen.findByTestId("dashboard-defects")).not.toHaveTextContent("SUIT-SCOPE");
    expect(queried).toEqual(new Set(["prj_demo", "prj_empty"]));
  });

  it("opens the existing manual case and suite forms and posts a trimmed defect exactly once", async () => {
    mockGate("NOT_RUN");
    const filed = vi.fn();
    server.use(
      http.post("*/api/v1/defects", async ({ request }) => {
        filed(await request.json());
        return HttpResponse.json({ id: "def_3", public_id: "DEF-3" }, { status: 201 });
      }),
    );
    renderDashboard();
    const actions = await screen.findByTestId("dashboard-actions", undefined, { timeout: 3000 });
    const clickAction = (name: string) =>
      fireEvent.click(within(actions).getByRole("button", { name }));
    clickAction("新建用例");
    const createCase = await screen.findByTestId("create-case-dialog");
    expect(within(createCase).getByTestId("create-case-suite")).toHaveValue("ste_smoke");
    fireEvent.click(within(createCase).getByRole("button", { name: "取消" }));
    clickAction("创建测试集");
    const createSuite = await screen.findByTestId("create-suite-dialog");
    fireEvent.click(within(createSuite).getByRole("button", { name: "取消" }));
    clickAction("提交缺陷");
    const dialog = within(await screen.findByTestId("submit-defect-dialog"));
    const submit = dialog.getByRole("button", { name: "提交缺陷" });
    fireEvent.change(dialog.getByLabelText("缺陷标题"), { target: { value: "  " } });
    expect(submit).toBeDisabled();
    fireEvent.change(dialog.getByLabelText("缺陷标题"), { target: { value: "  跨页表格错位 " } });
    fireEvent.change(dialog.getByLabelText("严重程度"), { target: { value: "HIGH" } });
    fireEvent.click(submit);
    fireEvent.click(submit);
    await waitFor(() =>
      expect(screen.queryByTestId("submit-defect-dialog")).not.toBeInTheDocument(),
    );
    expect(filed).toHaveBeenCalledExactlyOnceWith({
      title: "跨页表格错位",
      severity: "HIGH",
      description: null,
    });
    expect(within(actions).getByRole("link", { name: "查看报告" })).toHaveAttribute(
      "href",
      "/analytics",
    );
  });

  it.each(["QA", "VIEWER"] as const)(
    "honors %s permissions without requesting admin logs",
    async (role) => {
      const audit = vi.fn();
      server.use(
        meHandler(role),
        http.get("*/api/v1/audit-logs", () => {
          audit();
          return new HttpResponse(null, { status: 403 });
        }),
      );
      renderDashboard();
      const actions = await screen.findByTestId("dashboard-actions", undefined, { timeout: 3000 });
      expect(within(actions).queryAllByRole("button")).toHaveLength(role === "QA" ? 3 : 0);
      expect(audit).not.toHaveBeenCalled();
      expect(screen.queryByTestId("dashboard-agent-activity")).not.toBeInTheDocument();
      expect(within(actions).getByRole("link", { name: "查看报告" })).toHaveAttribute(
        "href",
        "/analytics",
      );
    },
  );

  function mockGate(status: string, suiteId: string | null = "gate_1") {
    const launches = vi.fn();
    // 非成员会弹出创建工作区对话框，门禁场景使用有执行权限的工作区成员。
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          ...ME,
          memberships: [
            {
              workspace_id: "ws_demo",
              role: "QA",
              workspace: { id: "ws_demo", slug: "demo", name: "Demo" },
            },
          ],
        }),
      ),
      http.get("*/api/v1/projects/prj_demo", () =>
        HttpResponse.json({ id: "prj_demo", gating_suite_id: suiteId }),
      ),
      http.get("*/api/v1/analytics/readiness", () =>
        HttpResponse.json({
          score: status === "PASS" ? 100 : 0,
          gate_status: status,
          blockers: [],
        }),
      ),
      http.post("*/api/v1/suites/:id/run", async ({ params, request }) => {
        launches(params["id"], await request.json());
        return HttpResponse.json(
          { id: "run_gate", publicId: "R-1800", status: "QUEUED" },
          { status: 202 },
        );
      }),
    );
    return launches;
  }

  it.each([
    ["NOT_CONFIGURED", "未配置门禁测试集", null],
    ["NOT_RUN", "门禁测试集尚未执行", "gate_1"],
    ["QUEUED", "门禁测试集排队中", "gate_1"],
    ["RUNNING", "门禁测试集执行中", "gate_1"],
    ["EMPTY", "门禁测试集没有有效用例", "gate_1"],
    ["NO_STEPS", "门禁用例缺少步骤", "gate_1"],
    ["UNAVAILABLE", "门禁测试集不可用", "gate_1"],
  ] as const)(
    "disables unsafe dispatch for %s and explains why",
    async (status, label, suiteId) => {
      await i18n.changeLanguage("zh");
      const launches = mockGate(status, suiteId);
      renderDashboard();
      const card = await screen.findByTestId("dashboard-readiness", undefined, { timeout: 3000 });
      setCaps(status === "NOT_RUN" ? ZERO_CAPS : CLOUD_CAPS);
      expect(card).toHaveTextContent(label);
      expect(card).not.toHaveTextContent("门禁测试集已通过");
      const button = screen.getByRole("button", { name: "运行门禁测试集" });
      expect(button).toBeDisabled();
      const reason =
        status === "NOT_RUN"
          ? i18n.t("cases.verify")
          : status === "NOT_CONFIGURED"
            ? i18n.t("gate.configure")
            : label;
      expect(button.getAttribute("title")).toContain(reason);
      fireEvent.click(button);
      expect(launches).not.toHaveBeenCalled();
    },
  );

  it("launches one current gate bundle, then opens the accepted run", async () => {
    await i18n.changeLanguage("zh");
    const launches = mockGate("NOT_RUN");
    const router = renderDashboard();
    await screen.findByTestId("dashboard-readiness", undefined, { timeout: 3000 });
    setCaps(CLOUD_CAPS);
    const button = screen.getByRole("button", { name: "运行门禁测试集" });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/runs/run_gate");
    });
    expect(launches).toHaveBeenCalledExactlyOnceWith("gate_1", {
      env: "staging",
      gatingProjectId: "prj_demo",
    });
  });

  it("keeps notifications and workspace creation, but not project creation, without membership", async () => {
    renderDashboardWithProject(null);
    expect(await screen.findByTestId("zero-workspace-create")).toBeEnabled();
    expect(screen.getByTestId("sidebar-bell")).toBeEnabled();
    expect(screen.queryByRole("button", { name: "新建项目" })).not.toBeInTheDocument();
    expect(screen.queryByTestId("create-project-dialog")).not.toBeInTheDocument();
    expect(screen.queryByTestId("dashboard-kpis")).not.toBeInTheDocument();
  });

  it.each(["OWNER", "ADMIN"] as const)("lets %s create the first project", async (role) => {
    server.use(
      meHandler(role),
      http.get("*/api/v1/projects", () =>
        HttpResponse.json({ items: [], meta: { limit: 20, nextCursor: null } }),
      ),
    );
    renderDashboardWithProject(null);
    const dashboard = within(await screen.findByTestId("dashboard-screen"));
    fireEvent.click(await dashboard.findByRole("button", { name: "新建项目" }));
    expect(await screen.findByTestId("create-project-dialog")).toBeVisible();
    expect(screen.queryByTestId("dashboard-kpis")).not.toBeInTheDocument();
  });

  it.each(["QA", "VIEWER"] as const)("does not offer project creation to %s", async (role) => {
    server.use(
      meHandler(role),
      http.get("*/api/v1/projects", () =>
        HttpResponse.json({ items: [], meta: { limit: 20, nextCursor: null } }),
      ),
    );
    renderDashboardWithProject(null);
    expect(await screen.findByTestId("dashboard-screen")).toHaveTextContent("工作区");
    expect(screen.queryByRole("button", { name: "新建项目" })).not.toBeInTheDocument();
  });

  it("renders the onboarding checklist with pending steps when a project exists", async () => {
    renderDashboardWithProject("prj_demo");
    const card = await screen.findByTestId("onboarding-card", undefined, { timeout: 3000 });
    expect(card).toHaveTextContent(/开始使用/);
    // 默认夹具中没有用例 / 执行 / 密钥，除了种入的
    // 项目 → 用例/执行/API 密钥步骤渲染为待处理动作。
    expect(screen.getByTestId("onboarding-step-project")).toHaveTextContent(/创建项目/);
    expect(screen.getByTestId("onboarding-step-case")).toBeInTheDocument();
    expect(screen.getByTestId("onboarding-step-run")).toBeInTheDocument();
    expect(screen.getByTestId("onboarding-action-apikey")).toHaveAttribute(
      "href",
      "/settings?tab=api-keys",
    );
  });

  it("hides the onboarding card after dismissal and persists it", async () => {
    // 关闭状态按工作区存取，因此必须先设置活动工作区。
    // `_app.beforeLoad` 现在会为一个真正
    // 零成员身份的用户（见 `_app.test.tsx` 回归测试），因此
    // 这个场景需要在 `ws_demo` 中有真实成员身份才符合实际。
    useActiveWorkspace.setState({ workspaceId: "ws_demo" });
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({
          ...ME,
          memberships: [
            {
              workspace_id: "ws_demo",
              role: "OWNER",
              workspace: { id: "ws_demo", slug: "demo", name: "Demo" },
            },
          ],
        }),
      ),
    );
    if (typeof localStorage !== "undefined") {
      localStorage.setItem(ONBOARDING_DISMISS_KEY, "1");
    }
    renderDashboardWithProject("prj_demo");
    await screen.findByTestId("dashboard-kpis", undefined, { timeout: 3000 });
    expect(screen.queryByTestId("onboarding-card")).not.toBeInTheDocument();
  });
});
