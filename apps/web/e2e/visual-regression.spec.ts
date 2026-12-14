/**
 * M1d-31 visual-regression E2E spec.
 *
 * Approach: backend-agnostic, same interception pattern as m1b-smoke.spec.ts.
 * Every /capabilities and /api/v1/** GET is intercepted by page.route() and
 * answered from inline fixtures. The Vite dev server runs on :3000.
 *
 * IMPORTANT — baselines are generated in CI via:
 *   playwright test visual-regression.spec.ts --update-snapshots
 * Baseline PNGs are NOT committed from a local sandbox because font rendering
 * and sub-pixel antialiasing differ per platform/OS. The CI runner is the
 * canonical source of truth for snapshots.
 *
 * Snapshot directories (apps/web/e2e/**-snapshots/) are gitignored.
 */
import { test, expect, type Route } from "@playwright/test";

import { PROJECT, PROJECTS_PAGE } from "./mock-project";
import capabilitiesZero from "../src/mocks/fixtures/capabilities-zero.json" with { type: "json" };
import cases from "../src/mocks/fixtures/cases.json" with { type: "json" };
import coverage from "../src/mocks/fixtures/coverage.json" with { type: "json" };
import defects from "../src/mocks/fixtures/defects.json" with { type: "json" };
import docs from "../src/mocks/fixtures/docs.json" with { type: "json" };
import flaky from "../src/mocks/fixtures/flaky.json" with { type: "json" };
import heatmap from "../src/mocks/fixtures/heatmap.json" with { type: "json" };
import inbox from "../src/mocks/fixtures/inbox.json" with { type: "json" };
import integrations from "../src/mocks/fixtures/integrations.json" with { type: "json" };
import kpis from "../src/mocks/fixtures/kpis.json" with { type: "json" };
import mcpProviders from "../src/mocks/fixtures/mcp-providers.json" with { type: "json" };
import passRate from "../src/mocks/fixtures/pass-rate.json" with { type: "json" };
import readiness from "../src/mocks/fixtures/readiness.json" with { type: "json" };
import runs from "../src/mocks/fixtures/runs.json" with { type: "json" };
import suites from "../src/mocks/fixtures/suites.json" with { type: "json" };
import traceability from "../src/mocks/fixtures/traceability.json" with { type: "json" };

const ME = {
  id: "550e8400-e29b-41d4-a716-446655440000",
  email: "zhangmin@example-retail.local",
  name: "张敏",
  avatar_url: null,
  memberships: [
    {
      workspace_id: "ws_1",
      role: "OWNER",
      workspace: { id: "ws_1", slug: "example-retail", name: "示例零售" },
    },
  ],
};

const RUNS_SUMMARY = {
  activeNow: 1,
  today: 24,
  passed: 22,
  failed: 2,
  avgDurationMs: 84000,
  queue: 3,
};

const EMPTY_PAGE = { items: [], meta: { nextCursor: null, limit: 20 } };
const EMPTY_ITEMS = { items: [] };

function fulfillJson(route: Route, body: unknown): Promise<void> {
  return route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

type RouteHandler = (route: Route) => Promise<void>;

/**
 * Route table mirrors m1b-smoke.spec.ts: specific paths first, generic prefix last.
 * Specific routes must come BEFORE their generic prefix (e.g. /runs/summary before /runs/).
 */
const ROUTE_TABLE: Array<{ match: (url: string) => boolean; handler: RouteHandler }> = [
  { match: (u) => /\/capabilities(\?|$)/.test(u), handler: (r) => fulfillJson(r, capabilitiesZero) },

  { match: (u) => /\/api\/v1\/projects\/[^/]+/.test(u), handler: (r) => fulfillJson(r, PROJECT) },
  { match: (u) => u.includes("/api/v1/projects"), handler: (r) => fulfillJson(r, PROJECTS_PAGE) },
  // Auth
  { match: (u) => u.includes("/api/v1/auth/me"), handler: (r) => fulfillJson(r, ME) },

  // Analytics
  { match: (u) => u.includes("/api/v1/analytics/kpis"), handler: (r) => fulfillJson(r, kpis) },
  { match: (u) => u.includes("/api/v1/analytics/pass-rate"), handler: (r) => fulfillJson(r, passRate) },
  { match: (u) => u.includes("/api/v1/analytics/coverage"), handler: (r) => fulfillJson(r, coverage) },
  { match: (u) => u.includes("/api/v1/analytics/flaky"), handler: (r) => fulfillJson(r, flaky) },
  { match: (u) => u.includes("/api/v1/analytics/heatmap"), handler: (r) => fulfillJson(r, heatmap) },
  { match: (u) => u.includes("/api/v1/analytics/readiness"), handler: (r) => fulfillJson(r, readiness) },

  // Runs — order matters: /runs/summary before /runs/:id and /runs.
  { match: (u) => u.includes("/api/v1/runs/summary"), handler: (r) => fulfillJson(r, RUNS_SUMMARY) },
  { match: (u) => /\/api\/v1\/runs\/[^/]+\/steps/.test(u), handler: (r) => fulfillJson(r, EMPTY_ITEMS) },
  { match: (u) => /\/api\/v1\/runs\/[^/]+\/logs/.test(u), handler: (r) => fulfillJson(r, { lines: [], nextCursor: null }) },
  { match: (u) => /\/api\/v1\/runs\/[^/]+\/artifacts/.test(u), handler: (r) => fulfillJson(r, EMPTY_ITEMS) },
  { match: (u) => /\/api\/v1\/runs\/[^/]+\/network/.test(u), handler: (r) => fulfillJson(r, EMPTY_ITEMS) },
  { match: (u) => u.includes("/api/v1/runs"), handler: (r) => fulfillJson(r, runs) },

  // TCM
  { match: (u) => u.includes("/api/v1/test-cases"), handler: (r) => fulfillJson(r, cases) },
  { match: (u) => u.includes("/api/v1/suites"), handler: (r) => fulfillJson(r, suites.items) },

  // Other resources
  { match: (u) => u.includes("/api/v1/defects"), handler: (r) => fulfillJson(r, defects) },
  { match: (u) => u.includes("/api/v1/documents"), handler: (r) => fulfillJson(r, docs) },
  { match: (u) => u.includes("/api/v1/integrations"), handler: (r) => fulfillJson(r, integrations) },
  { match: (u) => u.includes("/api/v1/traceability/matrix"), handler: (r) => fulfillJson(r, traceability) },
  { match: (u) => u.includes("/api/v1/mcp/providers"), handler: (r) => fulfillJson(r, mcpProviders) },
  { match: (u) => u.includes("/api/v1/inbox"), handler: (r) => fulfillJson(r, inbox) },
  { match: (u) => u.includes("/api/v1/audit-logs"), handler: (r) => fulfillJson(r, EMPTY_ITEMS) },
];

test.beforeEach(async ({ page }) => {
  await page.routeWebSocket("**/ws**", () => {});
  await page.route("**/*", async (route) => {
    const req = route.request();
    const url = req.url();
    const isApi = url.includes("/api/v1/") || url.includes("/capabilities");
    if (!isApi) return route.continue();
    if (req.method() !== "GET") return route.continue();

    const entry = ROUTE_TABLE.find((e) => e.match(url));
    if (entry) return entry.handler(route);
    return fulfillJson(route, EMPTY_PAGE);
  });
});

/**
 * Visual regression: Cases edit screen.
 *
 * Navigates to /cases, waits for the "Test Cases" heading to be visible
 * (data has resolved), then takes a full-page screenshot and compares to the
 * stored baseline with a 5% pixel-ratio tolerance.
 */
test("visual-regression: cases screen", async ({ page }) => {
  await page.goto("/cases");
  await expect(
    page.getByRole("heading", { name: "测试用例", level: 2 }),
  ).toBeVisible({ timeout: 10_000 });

  await expect(page).toHaveScreenshot("cases.png", {
    maxDiffPixelRatio: 0.05,
    fullPage: true,
  });
});

/**
 * Visual regression: Defects screen.
 */
test("visual-regression: defects screen", async ({ page }) => {
  await page.goto("/defects");
  await expect(
    page.getByRole("heading", { name: "缺陷", level: 2 }),
  ).toBeVisible({ timeout: 10_000 });

  await expect(page).toHaveScreenshot("defects.png", {
    maxDiffPixelRatio: 0.05,
    fullPage: true,
  });
});

/**
 * Visual regression: Integrations screen.
 */
test("visual-regression: integrations screen", async ({ page }) => {
  await page.goto("/integrations");
  await expect(
    page.getByRole("heading", { name: "集成", level: 2 }),
  ).toBeVisible({ timeout: 10_000 });

  await expect(page).toHaveScreenshot("integrations.png", {
    maxDiffPixelRatio: 0.05,
    fullPage: true,
  });
});

/**
 * Visual regression: Dashboard screen.
 */
test("visual-regression: dashboard screen", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(
    page.getByRole("heading", { name: "仪表盘", level: 2 }),
  ).toBeVisible({ timeout: 10_000 });

  await expect(page).toHaveScreenshot("dashboard.png", {
    maxDiffPixelRatio: 0.05,
    fullPage: true,
  });
});

test("dashboard desktop density keeps mobile controls spacious", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/dashboard");
  const dashboard = page.getByTestId("dashboard-screen");
  const topbar = page.getByTestId("topbar");
  const results = page.getByTestId("dashboard-pass-rate");
  const metrics = page.getByTestId("dashboard-kpis");
  await expect(results).toBeVisible();
  await expect(topbar).toHaveCSS("height", "54px");
  await expect(dashboard).toHaveCSS("gap", "12px");
  await expect(page.getByRole("main")).toHaveCSS("padding-top", "18px");
  expect((await metrics.boundingBox())!.height).toBeLessThanOrEqual(100);
  expect((await results.boundingBox())!.height).toBeLessThanOrEqual(228);

  await page.setViewportSize({ width: 320, height: 720 });
  await expect(topbar).toHaveCSS("height", "59px");
  await expect(dashboard).toHaveCSS("gap", "16px");
  await expect(page.getByRole("main")).toHaveCSS("padding-top", "16px");
  for (const region of [topbar, page.getByRole("main")]) {
    const { tagName, scrollWidth, clientWidth } = await region.evaluate((el) => ({
      tagName: el.tagName,
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
    }));
    expect(scrollWidth - clientWidth, tagName).toBeLessThanOrEqual(1);
  }
  const search = page.getByTestId("topbar-search-trigger");
  expect((await search.boundingBox())!.height).toBeGreaterThanOrEqual(36);
  await search.click({ trial: true });
  await expect(dashboard.getByRole("heading", { level: 1 })).toBeVisible();
});

test("typography density applies inside the dashboard and across modules", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const measured: Record<string, number> = {};
  async function below(name: string, locator: ReturnType<typeof page.locator>, previous: number) {
    await expect(locator).toBeVisible();
    const size = await locator.evaluate((el) => Number.parseFloat(getComputedStyle(el).fontSize));
    measured[name] = size;
    expect.soft(size, name).toBeLessThan(previous);
  }
  await page.goto("/dashboard");
  const dash = page.getByTestId("dashboard-screen");
  await below("body", page.locator("body"), 14);
  await below("navigation", page.getByTestId("topbar").locator("nav > div a").first(), 16);
  await below("dashboard.heading", dash.getByRole("heading", { level: 1 }), 29.9);
  await below("dashboard.kpiLabel", dash.getByTestId("kpi-card-label").first(), 16.6);
  await below("dashboard.kpiValue", dash.getByTestId("kpi-card-value").first(), 30.7);
  await below("dashboard.kpiHint", dash.locator(".dv-metric-hint").first(), 13.5);
  await below("dashboard.donut", dash.locator(".dv-donut strong"), 30.7);
  await below("dashboard.branch", dash.locator(".dv-branch-item").first(), 14.6);
  await below("dashboard.coverage", dash.locator(".dv-coverage-item").first(), 14.6);
  await below("dashboard.filter", dash.locator(".dv-filters button").first(), 14.4);
  await below("dashboard.tableHeader", dash.getByRole("columnheader").first(), 14.6);
  await below("dashboard.tableCell", dash.getByRole("cell").first(), 14.6);
  await below("dashboard.statusChip", dash.locator(".dv-chip").first(), 13.7);
  await below("dashboard.defect", dash.getByTestId("dashboard-defects").locator("li").first(), 14.6);
  await below("dashboard.guide", dash.getByTestId("onboarding-card").locator("p").first(), 14.6);
  await below("dashboard.quickAction", dash.getByTestId("dashboard-actions").getByRole("link").first(), 15.3);
  await below("dashboard.readiness", dash.getByTestId("dashboard-readiness").locator("p").first(), 14);
  await below("dashboard.agent", dash.getByTestId("dashboard-agent-activity").locator("p").first(), 15);

  await page.goto("/cases");
  await below("cases.tab", page.getByTestId("cases-tab-all"), 12.5);
  await below("cases.row", page.getByTestId("cases-tree-row").first(), 12.5);
  await below("cases.toolbar", page.getByTestId("generate-btn"), 14);
  await page.goto("/defects");
  await below("defects.title", page.getByTestId("defect-card").first().getByRole("heading", { level: 3 }), 14);
  await expect(page.getByTestId("defect-public-id").first()).toHaveCSS("font-size", "11px");
  await page.goto("/settings");
  await below("settings.tab", page.getByRole("tab").first(), 14);
  await below("settings.label", page.locator("label[for=current-password]"), 12.5);
  const password = page.locator("#current-password");
  await below("settings.input", password, 13);

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(password).toHaveCSS("font-size", "16px");
  await expect(page.getByTestId("change-password-submit")).toHaveCSS("height", "36px");
  await page.goto("/dashboard");
  await below("mobile.dashboard.kpiLabel", dash.getByTestId("kpi-card-label").first(), 15);
  expect(measured["mobile.dashboard.kpiLabel"]).toBeGreaterThanOrEqual(13);
  console.info("Computed UI font sizes (px): " + JSON.stringify(measured));
});
