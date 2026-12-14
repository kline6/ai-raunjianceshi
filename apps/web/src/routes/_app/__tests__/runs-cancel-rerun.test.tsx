import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  RouterProvider,
  createMemoryHistory,
  createRouter,
} from "@tanstack/react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import i18n from "@/i18n";
import { server } from "@/mocks/server";
import { routeTree } from "@/routeTree.gen";
import { CLOUD_CAPS, ZERO_CAPS, resetCaps, setCaps } from "@/test/capabilities";
import { installMockWs } from "@/test/mock-ws";

// M1d-33 —— 取消/重跑按钮接到 M1c 已发布的
// `POST /runs/:id/cancel` 与 `POST /runs/:id/rerun` 端点。这些测试
// 钉死这次重接线，使陈旧的「ships in M1c」`<DisabledTooltip>` 绝不会
// 重新退化回来。

function renderRuns(path = "/runs", caps = ZERO_CAPS) {
  setCaps(caps);
  server.use(http.get("*/capabilities", () => HttpResponse.json(caps)));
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
  return router;
}

// MSW 把 `/runs/summary` 匹配到 `/runs/:runId` 参数路由，因此任何
// 覆盖详情处理函数时必须先重新声明摘要处理函数，否则
// Suspense 摘要查询返回 500，整个面板落入错误
// 边界，之后详情（及其取消/重跑按钮）才能挂载。
const summaryHandler = http.get("*/api/v1/runs/summary", () =>
  HttpResponse.json({ activeNow: 1, today: 24, passed: 22, failed: 2, avgDurationMs: 84000, queue: 3 }),
);

// 构造指定状态下的执行详情主体，以便切换执行状态来验证
// 「进行中」（可取消）与「已终结」（可重跑）。
function runDetail(publicId: string, status: string) {
  return {
    id: `run_${publicId}`,
    public_id: publicId,
    project_id: "prj_demo",
    name: "Checkout flow rejects expired cards",
    branch: "main",
    commit_sha: "abcd123",
    env: "staging",
    status,
    trigger: "MANUAL",
    started_at: "2026-05-27T10:00:00Z",
    completed_at: status === "RUNNING" || status === "QUEUED" ? null : "2026-05-27T10:01:14Z",
    duration_ms: status === "RUNNING" || status === "QUEUED" ? null : 74000,
    summary:
      status === "RUNNING" || status === "QUEUED"
        ? null
        : { total_steps: 4, passed_steps: 3, failed_steps: 1, duration_ms: 74000 },
    created_at: "2026-05-27T10:00:00Z",
    updated_at: "2026-05-27T10:01:14Z",
    cases: [
      { case_id: "tc_1", case_public_id: "TC-101", case_title: "Valid card checkout", total_steps: 2 },
      { case_id: "tc_2", case_public_id: "TC-102", case_title: "Expired card checkout", total_steps: 2 },
    ],
  };
}

describe("M1d-33: run cancel/re-run rewire", () => {
  let restoreWs: () => void;

  beforeEach(() => {
    restoreWs = installMockWs().restore;
    server.use(
      http.get("*/api/v1/auth/me", () =>
        HttpResponse.json({ id: "u_demo", email: "2213858962@qq.com", name: "张敏", memberships: [{ workspace_id: "ws_1", role: "OWNER", workspace: { id: "ws_1", slug: "demo", name: "Demo" } }] }),
      ),
    );
    vi.stubGlobal("location", {
      pathname: "/runs",
      assign: vi.fn(),
      origin: "http://localhost",
    });
  });
  afterEach(() => {
    restoreWs();
    resetCaps();
    vi.unstubAllGlobals();
  });

  it("cancel_button_clickable_not_disabled", async () => {
    // 进行中（RUNNING）的执行可取消 —— 按钮必须可用，而不是
    // 禁用占位。
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/:runId", ({ params }) =>
        HttpResponse.json(runDetail(String(params["runId"]), "RUNNING")),
      ),
    );
    renderRuns("/runs?run=RUN-1001");
    const cancelButton = await screen.findByTestId("run-cancel-button", undefined, {
      timeout: 3000,
    });
    expect(cancelButton).not.toBeDisabled();
    expect(cancelButton).toHaveTextContent(/取消/);
  });

  it("cancel_button_calls_POST_runs_id_cancel_then_invalidates_run_query", async () => {
    let cancelCalls = 0;
    let detailCalls = 0;
    // 按钮把执行的 *内部* id（`run.id`）发送给端点；
    // 后端会用它 *public* id 回显该执行。详情查询是
    // 以 public id 为键，因此取消响应必须带上 `public_id:
    // `RUN-1001`，以便失效命中并触发重新拉取。
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/:runId", ({ params }) => {
        detailCalls += 1;
        return HttpResponse.json(runDetail(String(params["runId"]), "RUNNING"));
      }),
      http.post("*/api/v1/runs/:runId/cancel", () => {
        cancelCalls += 1;
        return HttpResponse.json(runDetail("RUN-1001", "CANCELED"));
      }),
    );
    const user = userEvent.setup();
    renderRuns("/runs?run=RUN-1001");
    const cancelButton = await screen.findByTestId("run-cancel-button", undefined, {
      timeout: 3000,
    });
    const detailCallsBefore = detailCalls;
    await user.click(cancelButton);
    // 取消端点恰好触发一次，携带的是所选执行 id……
    await waitFor(() => expect(cancelCalls).toBe(1));
    // ……且执行详情查询被失效，触发了一次重新拉取。
    await waitFor(() => expect(detailCalls).toBeGreaterThan(detailCallsBefore), {
      timeout: 3000,
    });
  });

  it("cancel_button_403_role_VIEWER_renders_capability_banner", async () => {
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/:runId", ({ params }) =>
        HttpResponse.json(runDetail(String(params["runId"]), "RUNNING")),
      ),
      http.post("*/api/v1/runs/:runId/cancel", () =>
        HttpResponse.json(
          { code: "FORBIDDEN", message: "VIEWER role cannot cancel runs" },
          { status: 403 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderRuns("/runs?run=RUN-1001");
    const cancelButton = await screen.findByTestId("run-cancel-button", undefined, {
      timeout: 3000,
    });
    await user.click(cancelButton);
    expect(
      await screen.findByTestId("run-cancel-forbidden-banner", undefined, { timeout: 3000 }),
    ).toBeInTheDocument();
  });

  it("blocks reruns when the runner flag is stale and the LLM needs validation", async () => {
    const rerun = vi.fn(() => HttpResponse.json({}, { status: 409 }));
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/RUN-1001", () => HttpResponse.json(runDetail("RUN-1001", "FAIL"))),
      http.post("*/api/v1/runs/:runId/rerun", rerun),
    );
    const user = userEvent.setup();
    renderRuns("/runs?run=RUN-1001", {
      ...CLOUD_CAPS,
      llm: { ...CLOUD_CAPS.llm, status: "validation_required" },
    });
    await screen.findByTestId("case-detail", undefined, { timeout: 3000 });
    const button = screen.getByTestId("run-rerun-button");
    expect(button).toBeDisabled();
    expect(button).toHaveAttribute("title", "请先在设置中校验工作区 LLM");
    expect(screen.queryByTestId("case-rerun-button")).not.toBeInTheDocument();
    await user.click(button);
    expect(screen.queryByTestId("rerun-selection-dialog")).not.toBeInTheDocument();
    expect(rerun).not.toHaveBeenCalled();
  });

  it.each(["/runs?run=RUN-1001", "/runs/RUN-1001"])(
    "discards the old rerun dialog after LLM revalidation on %s",
    async (path) => {
      const rerun = vi.fn(() => HttpResponse.json({}, { status: 409 }));
      server.use(
        summaryHandler,
        http.get("*/api/v1/runs/RUN-1001", () => HttpResponse.json(runDetail("RUN-1001", "FAIL"))),
        http.post("*/api/v1/runs/:runId/rerun", rerun),
      );
      const user = userEvent.setup();
      renderRuns(path, CLOUD_CAPS);
      const button = await screen.findByTestId("run-rerun-button", undefined, { timeout: 3000 });
      await waitFor(() => expect(button).toBeEnabled());
      await user.click(button);
      expect(await screen.findByTestId("rerun-selection-dialog")).toBeInTheDocument();

      setCaps(ZERO_CAPS);
      expect(button).toBeDisabled();
      expect(screen.queryByTestId("rerun-selection-dialog")).not.toBeInTheDocument();

      setCaps(CLOUD_CAPS);
      expect(button).toBeEnabled();
      expect(screen.queryByTestId("rerun-selection-dialog")).not.toBeInTheDocument();
      expect(rerun).not.toHaveBeenCalled();
      await user.click(button);
      expect(await screen.findByTestId("rerun-selection-dialog")).toBeInTheDocument();
    },
  );

  it("rerun_button_calls_POST_runs_id_rerun_navigates_to_new_run_id_on_success", async () => {
    let rerunCalls = 0;
    server.use(
      summaryHandler,
      // 默认详情为一个已终结的 FAIL 执行 —— 重跑可用。
      http.get("*/api/v1/runs/:runId", ({ params }) =>
        HttpResponse.json(runDetail(String(params["runId"]), "FAIL")),
      ),
      http.post("*/api/v1/runs/run_RUN-1001/rerun", () => {
        rerunCalls += 1;
        return HttpResponse.json(runDetail("RUN-502", "QUEUED"), { status: 202 });
      }),
    );
    const user = userEvent.setup();
    const router = renderRuns("/runs?run=RUN-1001", CLOUD_CAPS);
    const rerunButton = await screen.findByTestId("run-rerun-button", undefined, {
      timeout: 3000,
    });
    await waitFor(() => expect(rerunButton).toBeEnabled());
    await user.click(rerunButton);

    // 点击「重跑」打开 RerunSelectionDialog
    const submitBtn = await screen.findByTestId("rerun-dialog-submit", undefined, {
      timeout: 3000,
    });
    expect(submitBtn).toBeInTheDocument();
    await user.click(submitBtn);

    await waitFor(() => expect(rerunCalls).toBe(1));
    // 成功后，面板会导航到刚排队的执行。
    await waitFor(() =>
      expect((router.state.location.search as { run?: string }).run).toBe("RUN-502"),
    );
  });

  it("rerun_dialog_presets_and_selective_case_ids", async () => {
    let receivedBody: unknown;
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/:runId", ({ params }) =>
        HttpResponse.json(runDetail(String(params["runId"]), "FAIL")),
      ),
      http.post("*/api/v1/runs/run_RUN-1001/rerun", async ({ request }) => {
        receivedBody = await request.json();
        return HttpResponse.json(runDetail("RUN-503", "QUEUED"), { status: 202 });
      }),
    );
    const user = userEvent.setup();
    renderRuns("/runs?run=RUN-1001", CLOUD_CAPS);
    const rerunButton = await screen.findByTestId("run-rerun-button", undefined, {
      timeout: 3000,
    });
    await waitFor(() => expect(rerunButton).toBeEnabled());
    await user.click(rerunButton);

    const dialog = await screen.findByTestId("rerun-selection-dialog", undefined, {
      timeout: 3000,
    });
    expect(dialog).toBeInTheDocument();

    // 预设可用
    const selectAllBtn = screen.getByTestId("preset-select-all");
    await user.click(selectAllBtn);

    const submitBtn = screen.getByTestId("rerun-dialog-submit");
    expect(submitBtn).toHaveTextContent(/运行全部（2）个用例/);

    // 取消勾选一个用例
    const checkbox1 = screen.getByTestId("checkbox-case-tc_1");
    await user.click(checkbox1);

    expect(submitBtn).toHaveTextContent(/运行选中的 1 个测试用例/);
    await user.click(submitBtn);

    await waitFor(() =>
      expect(receivedBody).toMatchObject({ caseIds: ["tc_2"], case_ids: ["tc_2"] }),
    );
  });

  it("rerun_case_button_in_case_detail_panel_reruns_single_case", async () => {
    let receivedBody: unknown;
    server.use(
      summaryHandler,
      http.get("*/api/v1/runs/:runId", ({ params }) =>
        HttpResponse.json(runDetail(String(params["runId"]), "FAIL")),
      ),
      http.post("*/api/v1/runs/run_RUN-1001/rerun", async ({ request }) => {
        receivedBody = await request.json();
        return HttpResponse.json(runDetail("RUN-504", "QUEUED"), { status: 202 });
      }),
    );
    const user = userEvent.setup();
    const router = renderRuns("/runs?run=RUN-1001", CLOUD_CAPS);

    const caseRerunBtn = await screen.findByTestId("case-rerun-button", undefined, {
      timeout: 3000,
    });
    expect(caseRerunBtn).toBeEnabled();
    await user.click(caseRerunBtn);

    await waitFor(() =>
      expect(receivedBody).toMatchObject({ caseIds: ["tc_1"], case_ids: ["tc_1"] }),
    );
    await waitFor(() =>
      expect((router.state.location.search as { run?: string }).run).toBe("RUN-504"),
    );
  });

  it.each(["ERROR", "INTERRUPTED"])(
    "renders one %s banner and permits full rerun when no cases were recorded",
    async (status) => {
      const reason = "Runner process was interrupted unexpectedly";
      const rerun = vi.fn();
      server.use(
        summaryHandler,
        http.get("*/api/v1/runs/RUN-9999", () =>
          HttpResponse.json({
            ...runDetail("RUN-9999", status),
            summary: { total_steps: 0, passed_steps: 0, failed_steps: 0, duration_ms: 12000 },
            errorMessage: reason,
            cases: [],
          }),
        ),
        http.get("*/api/v1/runs/:runId/steps", () => HttpResponse.json([])),
        http.get("*/api/v1/runs/:runId/artifacts", () => HttpResponse.json([])),
        http.post("*/api/v1/runs/run_RUN-9999/rerun", async ({ request }) => {
          rerun(await request.json());
          return HttpResponse.json(
            { id: "run_RUN-505", publicId: "RUN-505", status: "QUEUED" },
            { status: 202 },
          );
        }),
      );

      const user = userEvent.setup();
      const router = renderRuns("/runs?run=RUN-9999", CLOUD_CAPS);
      const detail = await screen.findByTestId("run-detail", undefined, { timeout: 3000 });
      const banner = within(detail).getByTestId("run-interrupted-banner");
      const interrupted = status === "INTERRUPTED";
      expect(banner).toHaveTextContent(i18n.t(interrupted ? "runs.interrupted" : "runs.error"));
      expect(banner).toHaveTextContent(reason);
      const emptyState = interrupted ? "连接或执行在记录步骤之前被突然中断。" : "执行中断或出错";
      expect(within(detail).getByText(emptyState)).toBeInTheDocument();

      const rerunButton = within(detail).getByTestId("run-rerun-button");
      await waitFor(() => expect(rerunButton).toBeEnabled());
      const action = interrupted
        ? within(banner).getByRole("button", { name: i18n.t("runs.resume") })
        : rerunButton;
      expect(action).toBeEnabled();
      await user.click(action);
      const dialog = await screen.findByTestId("rerun-selection-dialog");
      expect(within(dialog).getByTestId("rerun-no-cases")).toBeInTheDocument();
      const submit = within(dialog).getByTestId("rerun-dialog-submit");
      expect(submit).toBeEnabled();
      expect(submit).toHaveTextContent("重跑完整测试集");
      await user.click(submit);

      await waitFor(() =>
        expect((router.state.location.search as { run?: string }).run).toBe("RUN-505"),
      );
      expect(rerun).toHaveBeenCalledTimes(1);
      const body: unknown = rerun.mock.calls[0]?.[0];
      expect(body).toMatchObject({ failedOnly: false });
      expect(body).not.toHaveProperty("case_ids");
      expect(body).not.toHaveProperty("caseIds");
    },
  );

  it("defects_page_no_longer_shows_ships_in_M1c_tooltip", async () => {
    renderRuns("/defects");
    // 等缺陷页面稳定下来，然后断言陈旧文案已消失。
    await screen.findByTestId("defects-screen", undefined, { timeout: 3000 }).catch(() => null);
    await waitFor(() => {
      expect(screen.queryByText(/ships in M1c/i)).toBeNull();
    });
  });
});
