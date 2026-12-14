import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRouter,
} from "@tanstack/react-router";
import { render, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "@/i18n";
import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";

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

function renderAnalytics() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ["/analytics"] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("Analytics screen", () => {
  beforeEach(() => {
    setCaps(ZERO_CAPS);
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({ id: "u_demo", email: "2213858962@qq.com", name: "张敏", memberships: [] }),
      ),
    );
    vi.stubGlobal("location", { pathname: "/analytics", assign: vi.fn(), origin: "http://localhost" });
  });
  afterEach(() => {
    resetCaps();
    vi.unstubAllGlobals();
  });

  it("renders the skeleton before analytics resolve", async () => {
    server.use(
      http.get("*/api/v1/analytics/readiness", async () => {
        await new Promise((r) => setTimeout(r, 50));
        return HttpResponse.json({ score: 0, blockers: [] });
      }),
    );
    renderAnalytics();
    expect(await screen.findByTestId("analytics-skeleton")).toBeInTheDocument();
  });

  it("renders gauges + trend + flaky + heatmap when data resolves", async () => {
    renderAnalytics();
    await screen.findByTestId("analytics-gauges", undefined, { timeout: 3000 });
    expect(screen.getAllByTestId("analytics-gauge-block").length).toBe(3);
    expect(screen.getByTestId("analytics-trend")).toBeInTheDocument();
    expect(screen.getByTestId("analytics-flaky")).toBeInTheDocument();
    expect(screen.getByTestId("analytics-heatmap-card")).toBeInTheDocument();
  });

  it.each([
    ["NOT_CONFIGURED", "未配置门禁测试集", 100],
    ["NOT_RUN", "门禁测试集尚未执行", 0],
    ["PASS", "门禁测试集已通过", 100],
    ["FAIL", "门禁测试集未通过", 0],
    ["ERROR", "门禁测试集执行出错", 0],
    ["RUNNING", "门禁测试集执行中", 0],
    ["INCOMPLETE", "门禁执行证据不完整", 0],
  ] as const)("reports %s from the gate, never from a lack of blockers", async (status, label, score) => {
    await i18n.changeLanguage("zh");
    server.use(
      http.get("*/api/v1/analytics/readiness", () =>
        HttpResponse.json({ gate_status: status, score, blockers: [] }),
      ),
    );
    renderAnalytics();
    await screen.findByTestId("analytics-gauges", undefined, { timeout: 3000 });
    expect(screen.getAllByTestId("analytics-gauge-block")[0]).toHaveTextContent(label);
    expect(screen.getAllByTestId("small-gauge")[0]).toHaveAttribute("data-value", String(score));
    expect(screen.queryByText("所有门禁通过")).not.toBeInTheDocument();
  });

  it("uses the weighted 7-day KPI, not the latest day or the daily average", async () => {
    // 1/1 + 1/3 = 2/4 (50%), not the last day (33%) or mean of days (67%).
    const periods: Array<string | null> = [];
    server.use(
      http.get("*/api/v1/analytics/kpis", ({ request }) => {
        periods.push(new URL(request.url).searchParams.get("period"));
        return HttpResponse.json({ runCount: 4, passRate: 2 / 4, avgDurationMs: 100, defectsOpen: 0 });
      }),
      http.get("*/api/v1/analytics/pass-rate", () =>
        HttpResponse.json({
          total: 4,
          series: [
            { date: "2026-12-11", passRate: 1 },
            { date: "2026-12-12", passRate: 1 / 3 },
          ],
        }),
      ),
    );
    renderAnalytics();
    await screen.findByTestId("analytics-gauges", undefined, { timeout: 3000 });
    const block = screen.getAllByTestId("analytics-gauge-block")[2]!;
    expect(within(block).getByTestId("small-gauge")).toHaveAttribute("data-value", "50");
    expect(block).toHaveTextContent("-67pp");
    expect(periods).toEqual(["7d"]);
  });

  it.each([
    { runCount: 0, total: 0 },
    { runCount: 3, total: 0 },
    { runCount: 3, total: 3 },
  ])("distinguishes no results from zero passes (runs=$runCount, terminal=$total)", async ({ runCount, total }) => {
    server.use(
      http.get("*/api/v1/analytics/kpis", () =>
        HttpResponse.json({ runCount, passRate: 0, avgDurationMs: 0, defectsOpen: 0 }),
      ),
      http.get("*/api/v1/analytics/pass-rate", () =>
        HttpResponse.json({ total, series: total ? [{ date: "2026-12-12", passRate: 0 }] : [] }),
      ),
    );
    renderAnalytics();
    await screen.findByTestId("analytics-gauges", undefined, { timeout: 3000 });
    const block = screen.getAllByTestId("analytics-gauge-block")[2]!;
    if (!total) {
      expect(within(block).queryByTestId("small-gauge")).toBeNull();
      expect(block).toHaveTextContent("—");
      expect(block).toHaveTextContent("暂无已完成的执行");
    } else {
      expect(within(block).getByTestId("small-gauge")).toHaveAttribute("data-value", "0");
    }
  });

  it("renders 14×20 = 280 heatmap cells", async () => {
    renderAnalytics();
    await screen.findByTestId("heatmap", undefined, { timeout: 3000 });
    const cells = screen.getAllByTestId("heatmap-cell");
    expect(cells.length).toBe(280);
  });

  it("renders empty flaky list when /analytics/flaky returns []", async () => {
    server.use(
      http.get("*/api/v1/analytics/flaky", () => HttpResponse.json({ items: [] })),
    );
    renderAnalytics();
    await screen.findByTestId("analytics-flaky", undefined, { timeout: 3000 });
    expect(screen.queryAllByTestId("analytics-flaky-row").length).toBe(0);
  });

  it("renders the error fallback when /analytics/readiness 500s", async () => {
    server.use(
      http.get("*/api/v1/analytics/readiness", () =>
        HttpResponse.json({ code: "BOOM", message: "nope" }, { status: 500 }),
      ),
    );
    renderAnalytics();
    expect(
      await screen.findByText(/分析数据加载失败/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });
});
