import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRouter,
} from "@tanstack/react-router";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";

function renderTrace() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ["/trace"] }),
    context: { queryClient },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("Traceability screen", () => {
  beforeEach(() => {
    setCaps(ZERO_CAPS);
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({ id: "u_demo", email: "2213858962@qq.com", name: "张敏", memberships: [{ workspace_id: "ws_1", role: "OWNER", workspace: { id: "ws_1", slug: "demo", name: "Demo" } }] }),
      ),
    );
    vi.stubGlobal("location", { pathname: "/trace", assign: vi.fn(), origin: "http://localhost" });
  });
  afterEach(() => {
    resetCaps();
    vi.unstubAllGlobals();
  });

  it("renders the skeleton before the matrix resolves", async () => {
    server.use(
      http.get("*/api/v1/traceability/matrix", async () => {
        await new Promise((r) => setTimeout(r, 50));
        return HttpResponse.json({ requirements: [], cases: [], defects: [] });
      }),
    );
    renderTrace();
    expect(await screen.findByTestId("trace-skeleton")).toBeInTheDocument();
  });

  it("renders 3 columns with requirements/cases/defects when data resolves", async () => {
    renderTrace();
    await screen.findByTestId("trace-grid", undefined, { timeout: 3000 });
    expect(screen.getAllByTestId("trace-req-row").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByTestId("trace-case-row").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByTestId("trace-defect-row").length).toBeGreaterThanOrEqual(1);
  });

  it("renders the empty state when there are no requirements", async () => {
    server.use(
      http.get("*/api/v1/traceability/matrix", () =>
        HttpResponse.json({ requirements: [], cases: [], defects: [] }),
      ),
    );
    renderTrace();
    expect(
      await screen.findByText(/尚未导入需求/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("renders the error fallback when /traceability/matrix 500s", async () => {
    server.use(
      http.get("*/api/v1/traceability/matrix", () =>
        HttpResponse.json({ code: "BOOM", message: "nope" }, { status: 500 }),
      ),
    );
    renderTrace();
    expect(
      await screen.findByText(/可追溯性矩阵加载失败/, undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });


  it("adds a PRD, reads its source and links a case through working APIs", async () => {
    const user = userEvent.setup();
    let created = false;
    let linked = false;
    let firstSave = true;
    const details = {
      id: "req_real", project_id: "prj_demo", public_id: "REQ-1003", title: "订单验收",
      description: "优惠券不得重复使用", source: "PRD", external_url: "https://example.test/prd",
    };
    server.use(
      http.get("*/api/v1/traceability/matrix", () => HttpResponse.json({
        requirements: created ? [{ id: "REQ-1003", record_id: "req_real", title: details.title, tests: linked ? ["TC-1"] : [] }] : [],
        cases: [{ id: "TC-1", record_id: "case_real", name: "优惠券", source: "MANUAL", status: "ACTIVE" }],
        defects: [],
      })),
      http.get("*/api/v1/requirements/req_real", () => HttpResponse.json(details)),
      http.post("*/api/v1/requirements", async ({ request }) => {
        if (firstSave) {
          firstSave = false;
          return HttpResponse.json({}, {status: 503});
        }
        expect(await request.json()).toEqual({
          projectId: "prj_demo", title: details.title, source: details.source,
          description: details.description, externalUrl: details.external_url,
        });
        created = true;
        return HttpResponse.json(details, { status: 201 });
      }),
      http.post("*/api/v1/requirements/req_real/links", async ({ request }) => {
        expect(await request.json()).toEqual({ testCaseId: "case_real" });
        linked = true;
        return HttpResponse.json({ id: "link_real" }, { status: 201 });
      }),
    );

    renderTrace();
    await user.click(await screen.findByRole("button", { name: "添加来源" }));
    await user.type(screen.getByLabelText("需求标题"), details.title);
    await user.type(screen.getByLabelText("来源正文"), details.description);
    await user.type(screen.getByLabelText("原文链接（可选）"), "javascript:alert(1)");
    await user.click(screen.getByRole("button", { name: "保存来源" }));
    expect(await screen.findByText(/有效的 HTTP 或 HTTPS/)).toBeInTheDocument();
    expect(firstSave).toBe(true);
    await user.clear(screen.getByLabelText("原文链接（可选）"));
    await user.type(screen.getByLabelText("原文链接（可选）"), details.external_url);
    await user.click(screen.getByRole("button", { name: "保存来源" }));
    expect(await screen.findByText("保存来源失败，内容已保留，请重试。")).toBeInTheDocument();
    expect(screen.getByLabelText("来源正文")).toHaveValue(details.description);
    await user.click(screen.getByRole("button", { name: "保存来源" }));
    expect(await screen.findByText(details.description)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "查看原文" })).toHaveAttribute("href", details.external_url);
    await user.selectOptions(screen.getByLabelText("选择用例"), "case_real");
    await user.click(screen.getByRole("button", { name: "关联用例" }));
    await waitFor(() => expect(screen.getByTestId("trace-case-row")).toHaveAttribute("data-linked", "true"));
  });

  it("does not offer to add a source to a read-only member", async () => {
    server.use(
      http.get("*/api/v1/auth/me", () => HttpResponse.json({
        id: "viewer", email: "viewer@example.test", memberships: [
          { workspace_id: "ws_1", role: "VIEWER", workspace: { id: "ws_1", slug: "demo", name: "Demo" } },
        ],
      })),
      http.get("*/api/v1/traceability/matrix", () =>
        HttpResponse.json({ requirements: [], cases: [], defects: [] }),
      ),
    );
    renderTrace();
    expect(await screen.findByText("尚未导入需求")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "添加来源" })).not.toBeInTheDocument();
  });

  it("clicking a requirement highlights its linked cases and defects", async () => {
    const user = userEvent.setup();
    renderTrace();
    const reqRows = await screen.findAllByTestId("trace-req-row", undefined, { timeout: 3000 });
    const req002 = reqRows.find((r) => r.getAttribute("data-req-id") === "REQ-002");
    expect(req002).toBeTruthy();
    await user.click(req002 as HTMLElement);
    // 夹具中 REQ-002 关联到 TC-204 + DEF-202。
    const caseRows = screen.getAllByTestId("trace-case-row");
    const tc204 = caseRows.find((r) => r.getAttribute("data-case-id") === "TC-204");
    expect(tc204?.getAttribute("data-linked")).toBe("true");
    const defectRows = screen.getAllByTestId("trace-defect-row");
    expect(
      defectRows.find((r) => r.getAttribute("data-defect-id") === "DEF-202")?.getAttribute("data-linked"),
    ).toBe("true");
  });
});
